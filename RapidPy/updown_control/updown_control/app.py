from __future__ import annotations

import configparser
import json
import math
import re
import shutil
import sys
import time
import threading
from contextlib import contextmanager
from functools import wraps
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Callable

import serial
from PySide6 import QtCore, QtGui, QtWidgets
from serial.tools import list_ports

try:
    from rapidpy_common.plots import pg
except Exception:  # pragma: no cover - optional at runtime
    pg = None


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.hardware import HardwareError, MotorAxisConfig, MotorControllerConfig, MotorSerialClient, MoveResult  # noqa: E402
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
)
from rapidpy_common.ui import apply_card_shadow, apply_window_bounds_guard, load_app_icon, set_app_icon  # noqa: E402
from rapidpy_common.widgets import ContentComboBox  # noqa: E402
from rapidpy_common.resources import asset_directory  # noqa: E402
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore, default_safety_path
from rapidpy_common.motor_diagnostic_safety import motor_diagnostic_operation, recover_motor_diagnostic
from rapidpy_common.paths import station_data_directory
from rapidpy_common.safety_ui import CloseoutGuard, LifecycleRunner, SafetyBanner
from rapidpy_common.startup_closeout import (
    CloseoutResult, SafeStateResult, SafetyLifecycle, describe_pending, owner_of,
)
from rapidpy_common.vacuum_diagnostic_safety import VacuumHoldSession, vacuum_binding, vacuum_serial_acknowledged


APP_SETTINGS_PATH = Path.home() / ".rapidpy_updown_settings.json"
APP_ID = "updown_control"
DEFAULT_SETTINGS_PATH = Path(__file__).resolve().parent.parent.parent.parent / "VB6" / "settings" / "Paleomag_v3.INI"


def _default_settings_path() -> Path:
    if getattr(sys, "_MEIPASS", None):
        return station_data_directory(APP_ID) / "Paleomag_v3.INI"
    return DEFAULT_SETTINGS_PATH


def _is_bundle_settings_path(path: Path) -> bool:
    bundle = getattr(sys, "_MEIPASS", None)
    if not bundle:
        return False
    bundle_path = Path(bundle).resolve()
    return any(candidate.is_relative_to(bundle_path) or any(
        re.fullmatch(r"_MEI\d+", parent.name, re.IGNORECASE) for parent in candidate.parents
    ) for candidate in (path.absolute(), path.resolve()))


TOP_SWITCH_BIT = 4
HIGH_SPEED_CONFIRM_CM_PER_SEC = 10.0
DEFAULT_MANUAL_SPEED_CM_PER_SEC = 1.0
POSITION_TOLERANCE_COUNTS = 150
FLOAT_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")
COMPACT_LAYOUT_THRESHOLD = 1200

_SEMANTIC_PREFIXES: dict[str, str] = {
    "neutral": "STATUS",
    "ready": "READY",
    "active": "ACTIVE",
    "warning": "WARNING",
    "error": "ERROR",
    "unavailable": "UNAVAILABLE",
    "simulated": "SIMULATED",
}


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
    object_name: str = "statusChip",
    show_prefix: bool = True,
) -> None:
    """Display state with an explicit textual prefix plus semantic colour."""
    normalized = level if level in _SEMANTIC_PREFIXES else "neutral"
    prefix = _SEMANTIC_PREFIXES[normalized]
    message = str(text).strip() or "Idle"
    visible = f"{prefix} — {message}" if show_prefix else message
    style_changed = label.objectName() != object_name or label.property("status") != normalized
    if style_changed:
        label.setObjectName(object_name)
        label.setProperty("status", normalized)
    label.setText(visible)
    if accessible_name:
        label.setAccessibleName(accessible_name)
    label.setAccessibleDescription(f"{prefix.title()} state: {message}")
    if style_changed:
        _repolish(label)


UPDOWN_GLASS_QSS = f"""
QMainWindow#updownWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 250, 248, 0.72));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.84), stop:1 rgba(255, 252, 250, 0.66));
    border: 1px solid rgba(255, 255, 255, 0.92);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 16px;
    margin: 0px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QFrame#livePanel {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(255, 255, 255, 0.72), stop:1 rgba(255, 248, 244, 0.50));
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 13px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 246, 242, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.24);
    border-left: 4px solid {GLASS.maroon};
    border-radius: 12px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QFrame#kpiTile {{
    background: rgba(255, 255, 255, 0.76);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 10px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QWidget#columnHost,
QMainWindow#updownWindow QWidget#glassBackdrop QWidget#layoutWrapper {{
    background: transparent;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#consoleTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13.5px;
    font-weight: 760;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 10px;
    font-weight: 760;
    letter-spacing: 0.8px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#subtitle,
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#compactSubtitle {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#kpiCaption {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 680;
    letter-spacing: 0.4px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#heroPosition {{
    color: {GLASS.maroon_dark};
    font-family: "Segoe UI", Consolas, monospace;
    font-size: 19px;
    font-weight: 800;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#heroPosition[status="ready"] {{
    color: #14532d;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#heroPosition[status="error"] {{
    color: #891d21;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#heroCm {{
    color: {GLASS.ink};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 13.5px;
    font-weight: 720;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#heroRaw {{
    color: {GLASS.muted};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    font-weight: 600;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#valuePill {{
    background: rgba(255, 255, 255, 0.84);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 9px;
    padding: 3px 6px;
    color: {GLASS.ink};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.2px;
    font-weight: 700;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#statusChip {{
    background: rgba(255, 255, 255, 0.78);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 9px;
    padding: 4px 9px;
    color: #493b3e;
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.88);
    border-color: rgba(21, 128, 61, 0.45);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.90);
    border-color: rgba(202, 138, 4, 0.50);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.50);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#statusChip[status="error"],
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.50);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.45);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#tableHint {{
    color: #4d3f3c;
    background: rgba(255, 252, 248, 0.76);
    border: 1px solid rgba(122, 2, 25, 0.12);
    border-radius: 8px;
    padding: 4px 7px;
    font-size: 10px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#safetyBanner {{
    color: #51360d;
    background: rgba(255, 247, 224, 0.86);
    border: 1px solid rgba(212, 150, 24, 0.42);
    border-left: 3px solid #c98a12;
    border-radius: 8px;
    padding: 4px 8px;
    font-size: 10px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#safetyBanner[faultActive="true"],
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#safetyBanner[status="error"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border: 1px solid rgba(185, 28, 28, 0.50);
    border-left: 3px solid #b91c1c;
    font-weight: 680;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#tableHint[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.72);
    border-color: rgba(21, 128, 61, 0.34);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#tableHint[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.80);
    border-color: rgba(202, 138, 4, 0.40);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#tableHint[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 243, 212, 0.88);
    border-color: rgba(180, 83, 9, 0.42);
    border-left: 3px solid #b87b12;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#tableHint[faultActive="true"],
QMainWindow#updownWindow QWidget#glassBackdrop QLabel#tableHint[status="error"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.90);
    border: 1px solid rgba(185, 28, 28, 0.48);
    border-left: 3px solid #b91c1c;
    font-weight: 660;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton {{
    min-height: 24px;
    padding: 4px 10px;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 600;
    color: {GLASS.ink};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(250, 245, 242, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.28);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton:hover {{
    background: rgba(255, 255, 255, 1.0);
    border-color: rgba(122, 2, 25, 0.52);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: rgba(56, 46, 48, 0.45);
    background: rgba(255, 255, 255, 0.42);
    border: 1px dashed rgba(122, 2, 25, 0.20);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    font-weight: 700;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.78);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 0.65);
    background: rgba(122, 2, 25, 0.35);
    border: 1px solid rgba(122, 2, 25, 0.25);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#secondaryTint {{
    color: {GLASS.maroon_dark};
    background: rgba(253, 181, 21, 0.24);
    border: 1px solid rgba(180, 120, 10, 0.48);
    font-weight: 680;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#secondaryTint:hover {{
    background: rgba(253, 181, 21, 0.40);
    border-color: rgba(122, 2, 25, 0.48);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#danger {{
    color: #ffffff;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #c62828, stop:1 #8e1518);
    border: 1px solid rgba(127, 29, 29, 0.85);
    font-weight: 740;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#danger:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #d93025, stop:1 #9f1b1e);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#danger:disabled {{
    color: rgba(127, 29, 29, 0.50);
    background: rgba(254, 226, 226, 0.55);
    border: 1px dashed rgba(185, 28, 28, 0.30);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#recoveryBtn {{
    color: #6b2b0a;
    background: rgba(255, 240, 214, 0.90);
    border: 1px solid rgba(180, 90, 15, 0.50);
    font-weight: 680;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton#recoveryBtn:hover {{
    background: rgba(255, 230, 186, 0.98);
    border-color: rgba(154, 52, 18, 0.65);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton[vacuumActive="true"] {{
    color: #ffffff;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1d7a53, stop:1 #145338);
    border: 1px solid rgba(20, 83, 56, 0.85);
    font-weight: 720;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPushButton[vacuumActive="true"]:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #238f62, stop:1 #186444);
}}
QMainWindow#updownWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#updownWindow QWidget#glassBackdrop QDoubleSpinBox,
QMainWindow#updownWindow QWidget#glassBackdrop QLineEdit,
QMainWindow#updownWindow QWidget#glassBackdrop QComboBox {{
    min-height: 24px;
    padding: 3px 7px;
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid rgba(122, 2, 25, 0.24);
    font-size: 11px;
    color: {GLASS.ink};
}}
QMainWindow#updownWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#updownWindow QWidget#glassBackdrop QDoubleSpinBox {{
    padding: 2px 22px 2px 6px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QComboBox {{
    padding-right: 26px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QComboBox::drop-down {{
    width: 22px;
    margin: 2px;
    border-radius: 6px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QAbstractSpinBox::up-button,
QMainWindow#updownWindow QWidget#glassBackdrop QAbstractSpinBox::down-button {{
    width: 18px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QAbstractSpinBox::up-button {{
    margin: 3px 3px 1px 0px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QAbstractSpinBox::down-button {{
    margin: 1px 3px 3px 0px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QAbstractSpinBox::up-arrow,
QMainWindow#updownWindow QWidget#glassBackdrop QAbstractSpinBox::down-arrow {{
    width: 10px;
    height: 10px;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QPlainTextEdit#console {{
    background: rgba(34, 24, 28, 0.90);
    color: #fff2ce;
    border-radius: 11px;
    border: 1px solid rgba(253, 181, 21, 0.30);
    padding: 7px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#updownWindow QWidget#glassBackdrop QFrame#divider {{
    background: rgba(122, 2, 25, 0.14);
    max-height: 1px;
    min-height: 1px;
}}
QMainWindow#updownWindow QStatusBar {{
    background: rgba(255, 252, 248, 0.84);
    border-top: 1px solid rgba(122, 2, 25, 0.16);
    color: {GLASS.ink};
    font-size: 11px;
    padding: 2px 10px;
}}
QMainWindow#updownWindow QStatusBar::item {{
    border: none;
}}
"""


@dataclass(slots=True)
class UpDownSettings:
    motor_port: str = ""
    squid_port: str = ""
    vacuum_port: str = ""
    squid_baud: int = 1200
    settings_path: str = field(default_factory=lambda: str(_default_settings_path()))
    min_raw_count: int = 0
    max_raw_count: int = 40000
    pickup_raw: int = 425_000
    dropoff_raw: int = 582_500
    susceptibility_meter_raw: int = 20_000
    z_velocity_raw: int = 2_500_000
    jog_step_raw: int = 4000
    target_raw: int = 0
    sample_height_cm: float = 2.54
    scan_half_range_cm: float = 2.0
    scan_step_cm: float = 0.1
    scan_settle_s: float = 1.0
    vacuum_enabled: bool = False


@dataclass(slots=True)
class SettingsProfile:
    path: Path
    motion_defaults: MotorControllerConfig
    updown_axis: MotorAxisConfig
    updown_motor_1cm: int
    zero_pos: int
    meas_pos: int
    af_pos: int
    irm_pos: int
    scoil_pos: int
    floor_pos: int
    sample_bottom: int
    sample_top: int
    sample_height_counts: int


@dataclass(slots=True)
class ProfileBand:
    label: str
    raw_top: int
    raw_bottom: int
    width: float
    fill_color: str
    outline_color: str
    side: str = "right"
    value_text: str | None = None


@dataclass(slots=True)
class ProfileIndicator:
    label: str
    raw_position: int
    side: str
    color: str
    value_text: str | None = None
    style: str = "bar"
    symbol: str = "dot"
    bar_half_width: float = 18.0
    emphasis: bool = False


@dataclass(slots=True)
class ProfileModel:
    range_top: int
    range_bottom: int
    top_switch_raw: int
    holder_bottom_raw: int
    sample_top_raw: int
    sample_bottom_raw: int
    zero_raw: int
    floor_raw: int
    live_raw: int | None
    bands: tuple[ProfileBand, ...]
    indicators: tuple[ProfileIndicator, ...]


@dataclass(slots=True)
class SquidCalibration:
    xcal: float = -3.410
    ycal: float = -3.470
    zcal: float = -2.516
    range_fact: float = 1e-5


@dataclass(slots=True)
class ScanPoint:
    index: int
    raw_position: int
    z_cm: float
    x_emu: float
    y_emu: float
    z_emu: float
    moment_emu: float


@dataclass(slots=True)
class ScanResult:
    points: list[ScanPoint]
    suggested_z_cm: float | None
    suggested_target_raw: int | None
    suggested_meas_pos_raw: int | None
    fit_method: str
    note: str = ""


class SquidCommunicationError(RuntimeError):
    pass


def _parse_ini_number(raw_value: str | None, default: float) -> float:
    if raw_value is None:
        return default
    text = raw_value.strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def _parse_ini_int(raw_value: str | None, default: int) -> int:
    return int(round(_parse_ini_number(raw_value, float(default))))


def _new_settings_config() -> configparser.ConfigParser:
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str
    return config


def _settings_json_payload_from_config(config: configparser.ConfigParser) -> dict[str, object]:
    return {
        "sections": [
            {
                "name": section,
                "entries": [{"key": key, "value": value} for key, value in config.items(section)],
            }
            for section in config.sections()
        ]
    }


def _settings_config_from_json_payload(payload: object) -> configparser.ConfigParser:
    if not isinstance(payload, dict):
        raise ValueError("JSON root must be an object.")

    if "sections" in payload:
        section_payloads = payload.get("sections")
        if not isinstance(section_payloads, list):
            raise ValueError("The 'sections' field must be a list.")
    else:
        section_payloads = [
            {
                "name": name,
                "entries": [{"key": key, "value": value} for key, value in values.items()],
            }
            for name, values in payload.items()
            if isinstance(values, dict)
        ]

    config = _new_settings_config()
    seen_sections: set[str] = set()
    for section_payload in section_payloads:
        if not isinstance(section_payload, dict):
            raise ValueError("Each section must be an object.")
        name = str(section_payload.get("name", "")).strip()
        if not name:
            raise ValueError("Each section needs a non-empty name.")
        if name in seen_sections:
            raise ValueError(f"Duplicate section name: {name}")
        seen_sections.add(name)
        config.add_section(name)
        entry_payloads = section_payload.get("entries", [])
        if not isinstance(entry_payloads, list):
            raise ValueError(f"Section {name} has an invalid entries list.")
        seen_keys: set[str] = set()
        for entry_payload in entry_payloads:
            if not isinstance(entry_payload, dict):
                raise ValueError(f"Section {name} has a non-object entry.")
            key = str(entry_payload.get("key", "")).strip()
            if not key:
                raise ValueError(f"Section {name} contains an empty key.")
            if key in seen_keys:
                raise ValueError(f"Section {name} contains duplicate key {key}.")
            seen_keys.add(key)
            value = entry_payload.get("value", "")
            config[name][key] = "" if value is None else str(value)
    return config


def _load_settings_config(settings_path: Path) -> configparser.ConfigParser:
    if not settings_path.exists():
        raise FileNotFoundError(f"Settings file not found: {settings_path}")
    if settings_path.suffix.lower() == ".json":
        payload = json.loads(settings_path.read_text(encoding="utf-8"))
        return _settings_config_from_json_payload(payload)
    config = _new_settings_config()
    config.read(settings_path, encoding="utf-8")
    return config


def load_settings(path: Path = APP_SETTINGS_PATH) -> UpDownSettings:
    if not path.exists():
        return UpDownSettings()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return UpDownSettings()

    merged = asdict(UpDownSettings())
    for key in merged:
        if key in payload:
            merged[key] = payload[key]
    settings_path = merged["settings_path"]
    if not isinstance(settings_path, str) or not settings_path.strip() or _is_bundle_settings_path(Path(settings_path)):
        merged["settings_path"] = str(_default_settings_path())
    half_range = payload.get("scan_half_range_cm")
    if isinstance(half_range, (int, float)) and (math.isclose(float(half_range), 0.1) or math.isclose(float(half_range), 0.2)):
        merged["scan_half_range_cm"] = 2.0
    step_cm = payload.get("scan_step_cm")
    if isinstance(step_cm, (int, float)) and math.isclose(float(step_cm), 0.01, rel_tol=0.0, abs_tol=1e-9):
        merged["scan_step_cm"] = 0.1
    settle_s = payload.get("scan_settle_s")
    if isinstance(settle_s, (int, float)) and math.isclose(float(settle_s), 0.1, rel_tol=0.0, abs_tol=1e-9):
        merged["scan_settle_s"] = 1.0
    return UpDownSettings(**merged)


def save_settings(settings: UpDownSettings, path: Path = APP_SETTINGS_PATH) -> None:
    if not settings.settings_path.strip() or _is_bundle_settings_path(Path(settings.settings_path)):
        settings = replace(settings, settings_path=str(_default_settings_path()))
    try:
        path.write_text(json.dumps(asdict(settings), indent=2, sort_keys=True), encoding="utf-8")
    except OSError:
        return


def _load_settings_profile(settings_path: Path) -> SettingsProfile:
    config = _load_settings_config(settings_path)

    motor_section = config["SteppingMotor"] if config.has_section("SteppingMotor") else {}
    program_section = config["MotorPrograms"] if config.has_section("MotorPrograms") else {}

    defaults = MotorControllerConfig(
        changer_speed=_parse_ini_int(motor_section.get("ChangerSpeed"), MotorControllerConfig().changer_speed),
        turner_speed=_parse_ini_int(motor_section.get("TurnerSpeed"), MotorControllerConfig().turner_speed),
        turning_motor_full_rotation=_parse_ini_int(
            motor_section.get("TurningMotorFullRotation"),
            MotorControllerConfig().turning_motor_full_rotation,
        ),
        turning_motor_1rps=_parse_ini_int(motor_section.get("TurningMotor1rps"), MotorControllerConfig().turning_motor_1rps),
        lift_speed_slow=_parse_ini_int(motor_section.get("LiftSpeedSlow"), MotorControllerConfig().lift_speed_slow),
        lift_speed_normal=_parse_ini_int(motor_section.get("LiftSpeedNormal"), MotorControllerConfig().lift_speed_normal),
        lift_speed_fast=_parse_ini_int(motor_section.get("LiftSpeedFast"), MotorControllerConfig().lift_speed_fast),
        lift_acceleration=_parse_ini_int(motor_section.get("LiftAcceleration"), MotorControllerConfig().lift_acceleration),
        meas_pos=_parse_ini_int(motor_section.get("MeasPos"), MotorControllerConfig().meas_pos),
        sample_bottom=_parse_ini_int(motor_section.get("SampleBottom"), MotorControllerConfig().sample_bottom),
        sample_height=_parse_ini_int(
            motor_section.get("SampleTop"), MotorControllerConfig().sample_bottom + MotorControllerConfig().sample_height,
        ) - _parse_ini_int(motor_section.get("SampleBottom"), MotorControllerConfig().sample_bottom),
        updown_torque_factor=_parse_ini_int(
            motor_section.get("UpDownTorqueFactor"),
            MotorControllerConfig().updown_torque_factor,
        ),
        pickup_torque_throttle=float(
            _parse_ini_number(motor_section.get("PickupTorqueThrottle"), MotorControllerConfig().pickup_torque_throttle)
        ),
    )
    sample_bottom = defaults.sample_bottom
    sample_top = _parse_ini_int(motor_section.get("SampleTop"), sample_bottom + defaults.sample_height)
    sample_height_counts = sample_top - sample_bottom
    updown_address = _parse_ini_int(program_section.get("MotorIDUpDown"), 16)
    updown_motor_1cm = _parse_ini_int(motor_section.get("UpDownMotor1cm"), 0)
    zero_pos = _parse_ini_int(motor_section.get("ZeroPos"), -50_000)
    meas_pos = _parse_ini_int(motor_section.get("MeasPos"), defaults.meas_pos)
    af_pos = _parse_ini_int(motor_section.get("AFPos"), -42_500)
    irm_pos = _parse_ini_int(motor_section.get("IRMPos"), -36_000)
    scoil_pos = _parse_ini_int(motor_section.get("SCoilPos"), -22_700)
    floor_pos = _parse_ini_int(motor_section.get("FloorPos"), -148_955)
    return SettingsProfile(
        path=settings_path,
        motion_defaults=defaults,
        updown_axis=MotorAxisConfig(name="UpDown", motor_id=3, address=updown_address),
        updown_motor_1cm=updown_motor_1cm,
        zero_pos=zero_pos,
        meas_pos=meas_pos,
        af_pos=af_pos,
        irm_pos=irm_pos,
        scoil_pos=scoil_pos,
        floor_pos=floor_pos,
        sample_bottom=sample_bottom,
        sample_top=sample_top,
        sample_height_counts=sample_height_counts,
    )


class VerticalProfileWidget(QtWidgets.QWidget):
    targetSelected = QtCore.Signal(str, int)
    targetActivated = QtCore.Signal(str, int)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._model: ProfileModel | None = None
        self._scan_points: tuple[ScanPoint, ...] = ()
        self._scan_center_cm = 0.0
        self._scan_half_range_cm = 2.0
        self._suggested_z_cm: float | None = None
        self._suggested_target_raw: int | None = None
        self._hit_regions: list[tuple[QtCore.QRectF, str, str, int]] = []
        self._selected_target_key: str | None = None
        self.setMinimumHeight(260)
        self.setMouseTracking(True)
        self.setAccessibleName("Magnetometer Z vertical profile and embedded Z-scan plot")
        self.setToolTip("Click any bore marker to load its raw target; double-click to move there.")
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)

    def set_profile(self, model: ProfileModel) -> None:
        self._model = model
        self.update()

    def set_scan_detail(
        self,
        points: list[ScanPoint],
        center_z_cm: float,
        half_range_cm: float,
        suggested_z_cm: float | None,
        suggested_target_raw: int | None,
    ) -> None:
        self._scan_points = tuple(points)
        self._scan_center_cm = center_z_cm
        self._scan_half_range_cm = max(half_range_cm, 0.05)
        self._suggested_z_cm = suggested_z_cm
        self._suggested_target_raw = suggested_target_raw
        self.update()

    def _hit_target_at(self, pos: QtCore.QPointF) -> tuple[str, str, int] | None:
        for rect, key, label, raw_position in reversed(self._hit_regions):
            if rect.contains(pos):
                return key, label, raw_position
        return None

    def _select_target(self, key: str | None) -> None:
        if self._selected_target_key == key:
            return
        self._selected_target_key = key
        self.update()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        target = self._hit_target_at(event.position())
        if target is None:
            self._select_target(None)
            event.accept()
            return
        key, label, raw_position = target
        self._select_target(key)
        self.targetSelected.emit(label, raw_position)
        event.accept()

    def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        target = self._hit_target_at(event.position())
        if target is None:
            event.accept()
            return
        key, label, raw_position = target
        self._select_target(key)
        self.targetSelected.emit(label, raw_position)
        self.targetActivated.emit(label, raw_position)
        event.accept()

    def _adjust_label_positions(self, targets: list[float], top: float, bottom: float, gap: float) -> list[float]:
        adjusted: list[float] = []
        for target in targets:
            y_pos = target if not adjusted else max(target, adjusted[-1] + gap)
            adjusted.append(y_pos)
        for index in range(len(adjusted) - 2, -1, -1):
            max_y = adjusted[index + 1] - gap
            if adjusted[index] > max_y:
                adjusted[index] = max_y
        shift = 0.0
        if adjusted:
            if adjusted[0] < top:
                shift = top - adjusted[0]
            if adjusted[-1] > bottom:
                shift = min(shift, bottom - adjusted[-1]) if shift else bottom - adjusted[-1]
        if shift:
            adjusted = [value + shift for value in adjusted]
        return adjusted

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        del event
        model = self._model
        if model is None or model.range_top == model.range_bottom:
            return

        self._hit_regions = []

        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(6, 4, -6, -4)
        painter.fillRect(self.rect(), QtCore.Qt.GlobalColor.transparent)

        panel = QtCore.QRectF(rect)
        painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 36), 1.0))
        painter.setBrush(QtGui.QColor(255, 251, 246, 224))
        painter.drawRoundedRect(panel, 16, 16)

        range_span = float(max(1, model.range_top - model.range_bottom))
        chart_top = panel.top() + 10
        chart_bottom = panel.bottom() - 10
        usable_top = chart_top + 14
        usable_bottom = chart_bottom - 12
        panel_w = panel.width()
        compact_profile = panel_w < 520.0
        body_w = min(112.0, max(62.0, panel_w * 0.14))
        right_col_w = min(220.0, max(116.0, panel_w * 0.28))
        center_x = panel.left() + max(178.0, min(panel_w * 0.50, panel_w - right_col_w - body_w / 2.0 - 20.0))

        def to_y(raw_position: float) -> float:
            ratio = (model.range_top - raw_position) / range_span
            return usable_top + ratio * (usable_bottom - usable_top)

        top_band_raw = max(band.raw_top for band in model.bands)
        bottom_band_raw = min(band.raw_bottom for band in model.bands)
        top_margin_raw = max(1400, int(abs(top_band_raw - model.holder_bottom_raw) * 0.12))
        bottom_margin_raw = max(900, int(abs(bottom_band_raw - top_band_raw) * 0.08))
        outer_top_raw = top_band_raw + top_margin_raw
        outer_bottom_raw = bottom_band_raw - bottom_margin_raw
        outer_top_y = max(panel.top() + 8.0, to_y(outer_top_raw))
        outer_bottom_y = min(panel.bottom() - 8.0, to_y(outer_bottom_raw))
        body_rect = QtCore.QRectF(center_x - body_w / 2.0, outer_top_y, body_w, max(outer_bottom_y - outer_top_y, 120.0))
        body_radius = min(56.0, body_w / 2.0)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor("#20181a"))
        painter.drawRoundedRect(body_rect, body_radius, body_radius)

        shell_thickness = 4.0
        shield_rect = body_rect.adjusted(shell_thickness, shell_thickness, -shell_thickness, -shell_thickness)
        shield_radius = max(10.0, body_rect.width() / 2.0 - shell_thickness)
        shield_gradient = QtGui.QLinearGradient(shield_rect.topLeft(), shield_rect.bottomRight())
        shield_gradient.setColorAt(0.0, QtGui.QColor("#fbf5ea"))
        shield_gradient.setColorAt(1.0, QtGui.QColor("#eadfce"))
        painter.setBrush(shield_gradient)
        painter.drawRoundedRect(shield_rect, shield_radius, shield_radius)

        bore_half_w = min(13.0, max(9.0, body_w * 0.12))
        bore_rect = QtCore.QRectF(center_x - bore_half_w, outer_top_y + 16, bore_half_w * 2.0, max(outer_bottom_y - outer_top_y - 32, 100.0))
        painter.setBrush(QtGui.QColor("#2b1d18"))
        painter.drawRoundedRect(bore_rect, bore_half_w, bore_half_w)
        painter.setBrush(QtGui.QColor("#4a3128"))
        painter.drawRoundedRect(bore_rect.adjusted(5, 9, -5, -9), max(5.0, bore_half_w - 5.0), max(5.0, bore_half_w - 5.0))

        zone_bands = sorted(model.bands, key=lambda band: band.raw_bottom, reverse=True)
        band_height = 9.0
        for band in zone_bands:
            center_y = to_y(band.raw_bottom)
            band_rect = QtCore.QRectF(center_x - band.width / 2.0, center_y - band_height / 2.0, band.width, band_height)
            fill = QtGui.QLinearGradient(band_rect.topLeft(), band_rect.bottomLeft())
            fill.setColorAt(0.0, QtGui.QColor(band.fill_color).lighter(112))
            fill.setColorAt(1.0, QtGui.QColor(band.fill_color).darker(112))
            painter.setPen(QtGui.QPen(QtGui.QColor(band.outline_color), 1.2))
            painter.setBrush(fill)
            painter.drawRoundedRect(band_rect, 3.0, 3.0)

        zero_y = to_y(model.zero_raw)
        painter.setPen(QtGui.QPen(QtGui.QColor("#8a6a44"), 1.0, QtCore.Qt.PenStyle.DashLine))
        painter.drawLine(QtCore.QPointF(bore_rect.left() - 14, zero_y), QtCore.QPointF(bore_rect.right() + 14, zero_y))

        holder_top_y = to_y(model.top_switch_raw) + 8
        holder_bottom_y = to_y(model.holder_bottom_raw)
        holder_rect = QtCore.QRectF(center_x - 5.0, holder_top_y, 10.0, max(holder_bottom_y - holder_top_y - 5.0, 16.0))
        painter.setPen(QtGui.QPen(QtGui.QColor("#725243"), 1.0))
        painter.setBrush(QtGui.QColor("#bea48f"))
        painter.drawRoundedRect(holder_rect, 5.0, 5.0)

        sample_bottom_y = to_y(model.sample_bottom_raw)
        stage_w = min(44.0, body_w * 0.42)
        stage_rect = QtCore.QRectF(center_x - stage_w / 2.0, sample_bottom_y - 4.0, stage_w, 8.0)
        painter.setPen(QtGui.QPen(QtGui.QColor("#31566d"), 1.1))
        painter.setBrush(QtGui.QColor("#7fa2b7"))
        painter.drawRoundedRect(stage_rect, 4.0, 4.0)

        label_height = min(46.0, max(32.0, panel.height() / 11.4))
        gap = 5.0 if panel.height() < 460.0 else 7.0
        left_indicators = [indicator for indicator in model.indicators if indicator.side == "left"]
        right_entries: list[tuple[str, object, float]] = [
            ("indicator", indicator, float(indicator.raw_position)) for indicator in model.indicators if indicator.side != "left"
        ]
        right_entries.extend(("band", band, float(band.raw_bottom)) for band in model.bands)
        right_entries.sort(key=lambda item: item[2], reverse=True)
        left_indicators.sort(key=lambda indicator: indicator.raw_position, reverse=True)

        left_targets = [to_y(indicator.raw_position) - label_height / 2.0 for indicator in left_indicators]
        right_targets = [to_y(position) - label_height / 2.0 for _, _, position in right_entries]
        left_y = self._adjust_label_positions(left_targets, panel.top() + 6, panel.bottom() - label_height - 6, label_height + gap)
        right_y = self._adjust_label_positions(right_targets, panel.top() + 6, panel.bottom() - label_height - 6, label_height + gap)
        left_clearance_top = (max(left_y) + label_height + 8.0) if left_y else (panel.top() + 14.0)

        measurement_band = model.bands[-1] if model.bands else None
        if measurement_band is not None:
            measurement_y = to_y(measurement_band.raw_bottom)
            plot_left = panel.left() + 8.0
            plot_right = body_rect.left() - 12.0
            plot_width = max(124.0, plot_right - plot_left)
            available_plot_h = max(130.0, panel.bottom() - 8.0 - left_clearance_top)
            plot_height = min(available_plot_h, min(390.0, max(160.0, available_plot_h * 0.94)))
            desired_top = measurement_y - plot_height / 2.0
            plot_top = min(
                max(desired_top, left_clearance_top),
                panel.bottom() - plot_height - 8.0,
            )
            plot_rect = QtCore.QRectF(plot_left, plot_top, plot_width, plot_height)

            painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 42), 1.0))
            painter.setBrush(QtGui.QColor(255, 255, 255, 224))
            painter.drawRoundedRect(plot_rect, 11, 11)

            plot_title_font = QtGui.QFont(self.font())
            plot_title_font.setPointSizeF(max(7.2, plot_title_font.pointSizeF() - (0.9 if compact_profile else 0.5)))
            plot_title_font.setBold(True)
            painter.setFont(plot_title_font)
            painter.setPen(QtGui.QColor("#5d0013"))
            plot_title_text = "Z-Scan Profile" if plot_width < 190.0 else "Z-Scan Moment Profile"
            painter.drawText(
                QtCore.QRectF(plot_rect.left() + 8.0, plot_rect.top() + 4.0, plot_rect.width() - 14.0, 14.0),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                plot_title_text,
            )

            left_axis_pad = 58.0 if plot_width >= 180.0 else 53.0
            plot_inner = plot_rect.adjusted(left_axis_pad, 22.0, -9.0, -32.0)

            moments = [point.moment_emu for point in self._scan_points]
            x_min = min(moments, default=0.0)
            x_max = max(moments, default=0.45)
            x_min = min(0.0, x_min)
            if math.isclose(x_max, x_min):
                x_max = x_min + max(abs(x_max) * 0.35, 0.35)
            else:
                x_max += max((x_max - x_min) * 0.12, 0.05)
            if x_max - x_min < 0.18:
                x_max = x_min + 0.18

            y_min = self._scan_center_cm - self._scan_half_range_cm
            y_max = self._scan_center_cm + self._scan_half_range_cm

            def to_plot(moment_emu: float, z_cm: float) -> QtCore.QPointF:
                x_ratio = (moment_emu - x_min) / max(x_max - x_min, 1e-6)
                y_ratio = (y_max - z_cm) / max(y_max - y_min, 1e-6)
                return QtCore.QPointF(
                    plot_inner.left() + x_ratio * plot_inner.width(),
                    plot_inner.top() + y_ratio * plot_inner.height(),
                )

            connector_anchor = QtCore.QPointF(body_rect.left() - 3.0, measurement_y)
            painter.setPen(QtGui.QPen(QtGui.QColor(180, 143, 103, 160), 1.0, QtCore.Qt.PenStyle.DashLine))
            painter.drawLine(plot_rect.topRight(), connector_anchor)
            painter.drawLine(plot_rect.bottomRight(), connector_anchor)

            grid_pen = QtGui.QPen(QtGui.QColor(145, 124, 112, 58), 0.9)
            for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
                y_line = plot_inner.top() + fraction * plot_inner.height()
                painter.setPen(grid_pen)
                painter.drawLine(QtCore.QPointF(plot_inner.left(), y_line), QtCore.QPointF(plot_inner.right(), y_line))
            for fraction in (0.0, 0.5, 1.0):
                x_line = plot_inner.left() + fraction * plot_inner.width()
                painter.setPen(grid_pen)
                painter.drawLine(QtCore.QPointF(x_line, plot_inner.top()), QtCore.QPointF(x_line, plot_inner.bottom()))

            painter.setPen(QtGui.QPen(QtGui.QColor("#5f5154"), 1.1))
            painter.drawLine(plot_inner.bottomLeft(), plot_inner.topLeft())
            painter.drawLine(plot_inner.bottomLeft(), plot_inner.bottomRight())

            axis_font = QtGui.QFont(self.font())
            axis_font.setPointSizeF(max(6.8, axis_font.pointSizeF() - (1.4 if compact_profile else 1.0)))
            painter.setFont(axis_font)
            painter.setPen(QtGui.QColor("#493b3e"))
            tick_left = plot_rect.left() + 14.0
            tick_w = max(24.0, plot_inner.left() - tick_left - 4.0)
            painter.drawText(
                QtCore.QRectF(tick_left, plot_inner.top() - 6.0, tick_w, 12.0),
                QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
                f"{y_max:+.2f}",
            )
            painter.drawText(
                QtCore.QRectF(tick_left, plot_inner.bottom() - 6.0, tick_w, 12.0),
                QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
                f"{y_min:+.2f}",
            )
            painter.drawText(
                QtCore.QRectF(plot_inner.left() - 2.0, plot_inner.bottom() + 3.0, 44.0, 12.0),
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                f"{x_min:.1f}",
            )
            painter.drawText(
                QtCore.QRectF(plot_inner.right() - 52.0, plot_inner.bottom() + 3.0, 54.0, 12.0),
                QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
                f"{x_max:.1f}",
            )
            painter.setPen(QtGui.QColor("#261e21"))
            painter.drawText(
                QtCore.QRectF(plot_inner.left(), plot_inner.bottom() + 16.0, plot_inner.width(), 13.0),
                QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignVCenter,
                "Moment (emu)",
            )
            painter.save()
            painter.translate(plot_rect.left() + 7.0, plot_inner.center().y())
            painter.rotate(-90)
            painter.drawText(
                QtCore.QRectF(-plot_inner.height() / 2.0, -6.5, plot_inner.height(), 13.0),
                QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignVCenter,
                "Z position (cm)",
            )
            painter.restore()

            if self._scan_points:
                ordered_points = sorted(self._scan_points, key=lambda point: point.z_cm)
                polyline = QtGui.QPainterPath()
                first_point = to_plot(ordered_points[0].moment_emu, ordered_points[0].z_cm)
                polyline.moveTo(first_point)
                for point in ordered_points[1:]:
                    polyline.lineTo(to_plot(point.moment_emu, point.z_cm))
                painter.setPen(QtGui.QPen(QtGui.QColor("#7a0219"), 2.0))
                painter.drawPath(polyline)
                painter.setBrush(QtGui.QColor("#fdb515"))
                painter.setPen(QtGui.QPen(QtGui.QColor("#7a0219"), 1.0))
                for point in ordered_points:
                    painter.drawEllipse(to_plot(point.moment_emu, point.z_cm), 3.0, 3.0)
            else:
                painter.setPen(QtGui.QColor(95, 81, 84, 150))
                painter.drawText(plot_inner, QtCore.Qt.AlignmentFlag.AlignCenter, "No scan data")

            if self._suggested_z_cm is not None and y_min <= self._suggested_z_cm <= y_max:
                suggested_y = to_plot(x_min, self._suggested_z_cm).y()
                painter.setPen(QtGui.QPen(QtGui.QColor("#0f766e"), 1.3, QtCore.Qt.PenStyle.DashLine))
                painter.drawLine(
                    QtCore.QPointF(plot_inner.left(), suggested_y),
                    QtCore.QPointF(plot_inner.right(), suggested_y),
                )
                painter.setPen(QtGui.QColor("#0f766e"))
                painter.drawText(
                    QtCore.QRectF(plot_inner.left() + 4, suggested_y - 13, plot_inner.width() - 8, 12),
                    QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                    "Opt",
                )

        title_font = QtGui.QFont(self.font())
        title_font.setPointSizeF(max(7.0, title_font.pointSizeF() - (1.2 if compact_profile else 0.5)))
        title_font.setBold(True)
        value_font = QtGui.QFont("Consolas")
        value_font.setPointSizeF(max(7.0, title_font.pointSizeF() - 0.1))

        def register_target(key: str, label: str, raw_position: int, *rects: QtCore.QRectF) -> None:
            for rect_value in rects:
                self._hit_regions.append((QtCore.QRectF(rect_value), key, label, int(raw_position)))

        def _draw_callout_chip(
            label_rect: QtCore.QRectF,
            accent_color: QtGui.QColor,
            title_text: str,
            value_text: str,
            text_align: QtCore.Qt.AlignmentFlag,
            is_selected: bool,
            accent_on_right: bool = False,
        ) -> None:
            painter.setPen(QtGui.QPen(QtGui.QColor("#7a0219") if is_selected else QtGui.QColor(122, 2, 25, 44), 1.8 if is_selected else 1.0))
            painter.setBrush(QtGui.QColor(255, 250, 246, 246) if is_selected else QtGui.QColor(255, 255, 255, 236))
            painter.drawRoundedRect(label_rect, 8, 8)
            bar_w = 3.0
            bar_x = (label_rect.right() - bar_w - 1.5) if accent_on_right else (label_rect.left() + 1.5)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(accent_color)
            painter.drawRoundedRect(QtCore.QRectF(bar_x, label_rect.top() + 4.0, bar_w, max(8.0, label_rect.height() - 8.0)), 1.5, 1.5)
            mid_y = label_rect.top() + label_rect.height() * 0.50
            left_pad = 6.0 if accent_on_right else 9.0
            right_pad = 9.0 if accent_on_right else 6.0
            text_w = max(24.0, label_rect.width() - left_pad - right_pad)
            title_fm = QtGui.QFontMetricsF(title_font)
            display_title = title_fm.elidedText(title_text, QtCore.Qt.TextElideMode.ElideRight, text_w)
            painter.setPen(QtGui.QColor("#261e21"))
            painter.setFont(title_font)
            painter.drawText(
                QtCore.QRectF(label_rect.left() + left_pad, label_rect.top() + 2.0, text_w, mid_y - label_rect.top() - 1.0),
                text_align,
                display_title,
            )
            painter.setPen(QtGui.QColor("#5f5154"))
            painter.setFont(value_font)
            painter.drawText(
                QtCore.QRectF(label_rect.left() + left_pad, mid_y, text_w, label_rect.bottom() - mid_y - 2.0),
                text_align,
                value_text,
            )

        def draw_indicator(indicator: ProfileIndicator, y_value: float, label_y: float) -> None:
            key = f"indicator:{indicator.label}"
            is_selected = self._selected_target_key == key
            color = QtGui.QColor(indicator.color)
            if indicator.side == "left":
                anchor_x = center_x - indicator.bar_half_width
                tick_end = body_rect.left() - 8
                max_avail = max(96.0, tick_end - panel.left() - 6.0)
                chip_w = min(210.0, max_avail)
                label_rect = QtCore.QRectF(max(panel.left() + 4.0, tick_end - chip_w - 2.0), label_y, chip_w, label_height)
                line_end = label_rect.right() + 2
                text_align = QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
            else:
                anchor_x = center_x + indicator.bar_half_width
                tick_end = body_rect.right() + 10
                max_avail = max(106.0, panel.right() - tick_end - 14.0)
                chip_w = min(228.0, max_avail)
                label_rect = QtCore.QRectF(tick_end + 6.0, label_y, chip_w, label_height)
                line_end = label_rect.left() - 2
                text_align = QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
            symbol_rect = QtCore.QRectF(center_x - 13.0, y_value - 11.0, 26.0, 22.0)

            painter.setPen(QtGui.QPen(color, 1.55 if indicator.emphasis else 1.15))
            if indicator.style == "bar":
                painter.drawLine(QtCore.QPointF(center_x - indicator.bar_half_width, y_value), QtCore.QPointF(center_x + indicator.bar_half_width, y_value))
            painter.drawLine(QtCore.QPointF(anchor_x, y_value), QtCore.QPointF(tick_end, y_value))
            painter.drawLine(QtCore.QPointF(tick_end, y_value), QtCore.QPointF(line_end, label_rect.center().y()))
            painter.setBrush(color)
            if indicator.symbol == "rect":
                painter.drawRoundedRect(QtCore.QRectF(center_x - 7.0, y_value - 4.5, 14.0, 9.0), 3.0, 3.0)
            else:
                dot_radius = 4.2 if indicator.emphasis else 3.0
                painter.drawEllipse(QtCore.QPointF(center_x, y_value), dot_radius, dot_radius)

            if is_selected:
                painter.setPen(QtGui.QPen(QtGui.QColor("#7a0219"), 2.0))
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(symbol_rect, 8.0, 8.0)

            _draw_callout_chip(
                label_rect,
                color,
                indicator.label,
                indicator.value_text or f"{indicator.raw_position:,} raw",
                text_align,
                is_selected,
                accent_on_right=(indicator.side == "left"),
            )
            if indicator.label != "Live Z":
                register_target(key, indicator.label, indicator.raw_position, label_rect, symbol_rect)

        def draw_band_label(band: ProfileBand, label_y: float) -> None:
            key = f"band:{band.label}"
            is_selected = self._selected_target_key == key
            center_y = to_y(band.raw_bottom)
            band_edge_x = center_x + band.width / 2.0
            tick_end = body_rect.right() + 10
            chip_w = min(228.0, max(106.0, panel.right() - tick_end - 14.0))
            label_rect = QtCore.QRectF(tick_end + 6.0, label_y, chip_w, label_height)
            band_rect = QtCore.QRectF(center_x - band.width / 2.0 - 7.0, center_y - 8.0, band.width + 14.0, 16.0)
            outline_color = QtGui.QColor(band.outline_color)
            painter.setPen(QtGui.QPen(outline_color, 1.15))
            painter.drawLine(QtCore.QPointF(band_edge_x, center_y), QtCore.QPointF(tick_end, center_y))
            painter.drawLine(QtCore.QPointF(tick_end, center_y), QtCore.QPointF(label_rect.left() - 2, label_rect.center().y()))
            if is_selected:
                painter.setPen(QtGui.QPen(QtGui.QColor("#7a0219"), 1.8))
                painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(band_rect, 7.0, 7.0)
            _draw_callout_chip(
                label_rect,
                outline_color,
                band.label,
                band.value_text or f"{band.raw_bottom:,} raw",
                QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
                is_selected,
                accent_on_right=False,
            )
            register_target(key, band.label, band.raw_bottom, label_rect, band_rect)

        for indicator, label_y in zip(left_indicators, left_y):
            draw_indicator(indicator, to_y(indicator.raw_position), label_y)

        for (entry_type, entry, position), label_y in zip(right_entries, right_y):
            if entry_type == "indicator":
                draw_indicator(entry, to_y(position), label_y)
            else:
                draw_band_label(entry, label_y)
        painter.end()


def read_calibration_from_settings(settings_path: Path) -> SquidCalibration:
    try:
        config = _load_settings_config(settings_path)
    except Exception:
        return SquidCalibration()

    section = config["MagnetometerCalibration"] if config.has_section("MagnetometerCalibration") else {}
    try:
        return SquidCalibration(
            xcal=float(section.get("XCal", "-3.410")),
            ycal=float(section.get("YCal", "-3.470")),
            zcal=float(section.get("ZCal", "-2.516")),
            range_fact=float(section.get("RangeFact", "0.00001")),
        )
    except ValueError:
        return SquidCalibration()


def read_calibration_from_ini(ini_path: Path) -> SquidCalibration:
    return read_calibration_from_settings(ini_path)


def _probe_squid_port(port: str) -> bool:
    try:
        with serial.Serial(
            port=port,
            baudrate=1200,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.25,
            write_timeout=0.25,
        ) as ser:
            ser.reset_input_buffer()
            ser.reset_output_buffer()
            ser.write(b"\rALC\r")
            ser.flush()
            time.sleep(0.08)
            ser.write(b"\rALD\r")
            ser.flush()
            time.sleep(0.12)

            def query(command: str, timeout_s: float = 0.35) -> str:
                ser.reset_input_buffer()
                ser.write(f"\r{command}\r".encode("ascii", errors="ignore"))
                ser.flush()
                deadline = time.monotonic() + timeout_s
                chunks = bytearray()
                while time.monotonic() < deadline:
                    byte = ser.read(1)
                    if not byte:
                        continue
                    if byte == b"\r":
                        if chunks:
                            break
                        continue
                    chunks.extend(byte)
                return chunks.decode("ascii", errors="ignore").strip()

            count_response = query("XSC")
            data_response = query("XSD")
            return FLOAT_RE.search(count_response) is not None and FLOAT_RE.search(data_response) is not None
    except (OSError, serial.SerialException):
        return False


def _moment_magnitude(x_emu: float, y_emu: float, z_emu: float) -> float:
    return math.sqrt(x_emu * x_emu + y_emu * y_emu + z_emu * z_emu)


def fit_best_measurement_position(points: list[ScanPoint]) -> tuple[float | None, str]:
    if not points:
        return None, "no-data"
    ordered = sorted(points, key=lambda point: point.z_cm)
    peak_index = max(range(len(ordered)), key=lambda idx: abs(ordered[idx].moment_emu))
    peak_point = ordered[peak_index]
    best_z = peak_point.z_cm
    method = "peak"

    if 0 < peak_index < len(ordered) - 1:
        left = ordered[peak_index - 1]
        mid = ordered[peak_index]
        right = ordered[peak_index + 1]
        x1, y1 = left.z_cm, left.moment_emu
        x2, y2 = mid.z_cm, mid.moment_emu
        x3, y3 = right.z_cm, right.moment_emu
        denom = (x1 - x2) * (x1 - x3) * (x2 - x3)
        if abs(denom) > 1e-12:
            a = (x3 * (y2 - y1) + x2 * (y1 - y3) + x1 * (y3 - y2)) / denom
            b = (x3 * x3 * (y1 - y2) + x2 * x2 * (y3 - y1) + x1 * x1 * (y2 - y3)) / denom
            if abs(a) > 1e-12:
                vertex = -b / (2.0 * a)
                if min(x1, x3) <= vertex <= max(x1, x3):
                    best_z = vertex
                    method = "quadratic"

    if method == "peak":
        threshold = abs(peak_point.moment_emu) * 0.95
        strong_points = [point for point in ordered if abs(point.moment_emu) >= threshold]
        weight_sum = sum(abs(point.moment_emu) for point in strong_points)
        if strong_points and weight_sum > 0:
            best_z = sum(point.z_cm * abs(point.moment_emu) for point in strong_points) / weight_sum
            method = "weighted"
    return best_z, method


@dataclass(frozen=True)
class SquidAxisSample:
    """One axis of a latched 2G read, with both components preserved."""

    axis: str
    counts: float
    dvm: float
    range_value: float = 1.0
    count_command: str = ""
    count_reply: str = ""
    data_command: str = ""
    data_reply: str = ""

    @property
    def raw_value(self) -> float:
        """VB6 ``getVal``: ``-val(data) - val(count) * rangeval``."""
        return -float(self.dvm) - float(self.counts) * float(self.range_value)


class RawSquidClient:
    #: VB6 ``LatchCount`` / ``LatchData`` holds; streams may override per call.
    LATCH_COUNT_HOLD_S = 0.10
    LATCH_DATA_HOLD_S = 0.12

    def __init__(self) -> None:
        self._serial: serial.Serial | None = None
        self._connection_failed = False
        self.reply_timeout_s = 1.0

    @property
    def is_connected(self) -> bool:
        return not self._connection_failed and self._serial is not None and self._serial.is_open is True

    def connect(
        self,
        port: str,
        baudrate: int = 1200,
        bytesize: int = serial.EIGHTBITS,
        parity: str = serial.PARITY_NONE,
        stopbits: float = serial.STOPBITS_ONE,
        timeout: float = 1.0,
    ) -> None:
        self.disconnect()
        try:
            self._serial = serial.Serial(
                port=port, baudrate=baudrate, bytesize=bytesize, parity=parity,
                stopbits=stopbits, timeout=timeout, write_timeout=timeout,
            )
            if self._serial.is_open is not True:
                raise SquidCommunicationError('Serial transport did not report an open connection.')
            self._serial.reset_input_buffer()
            self._serial.reset_output_buffer()
        except Exception as exc:
            self._connection_failed = True
            try:
                self.disconnect()
            except Exception as close_error:
                raise SquidCommunicationError(
                    f'SQUID connection failed: {exc}; cleanup failed, original handle retained: {close_error}'
                ) from exc
            raise SquidCommunicationError(f'SQUID connection failed: {exc}') from exc
        self._connection_failed = False

    def disconnect(self) -> None:
        if self._serial is not None:
            transport = self._serial
            transport.close()
            if transport.is_open:
                raise SquidCommunicationError('Original SQUID serial handle remains open after close.')
            self._serial = None
        self._connection_failed = False

    def _require_serial(self) -> serial.Serial:
        if not self.is_connected:
            raise SquidCommunicationError("SQUID serial port is not connected.")
        return self._serial

    def _send(self, command: str) -> None:
        port = self._require_serial()
        port.rts = True
        port.reset_output_buffer()
        paced = command.startswith("D")
        if paced:
            frames = [b"\r", *(f"{char}\r".encode("ascii") for char in command)]
        else:
            frames = [f"\r{command}\r".encode("ascii")]
        for payload in frames:
            if port.write(payload) != len(payload):
                raise SquidCommunicationError(f"Short SQUID write for {command!r}.")
            port.flush()
            if paced:
                time.sleep(0.15)

    def _read_response(self, timeout_s: float = 1.0) -> str:
        port = self._require_serial()
        deadline = time.monotonic() + timeout_s
        chunks = bytearray()
        terminated = False
        while time.monotonic() < deadline:
            byte = port.read(1)
            if not byte:
                continue
            if byte == b"\r":
                terminated = True
                break
            chunks.extend(byte)
        if not terminated:
            partial = chunks.decode("ascii", errors="ignore").strip()
            detail = f" Partial reply: {partial!r}." if partial else ""
            raise SquidCommunicationError(
                f"Timed out waiting for a terminated SQUID response.{detail}"
            )
        try:
            return chunks.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise SquidCommunicationError("SQUID response is not ASCII.") from exc

    def _query_float(self, command: str) -> float:
        return self._query_value(command)[0]

    def _query_value(self, command: str) -> tuple[float, str]:
        """Return the parsed value and the verbatim reply for ``command``."""
        # A late or unsolicited response cannot be correlated to a new 2G
        # command. Discard it before sending so a stale numeric line can never
        # be accepted as the current counter/DVM observation.
        self._require_serial().reset_input_buffer()
        self._send(command)
        response = self._read_response(self.reply_timeout_s)
        match = FLOAT_RE.match(response)
        if not match:
            raise SquidCommunicationError(f"No numeric value in SQUID response for {command!r}: {response!r}")
        value = float(match.group(0))
        if not math.isfinite(value):
            raise SquidCommunicationError(f"Non-finite SQUID response for {command!r}: {response!r}")
        return value, response

    # -- Atomic 2G 581 operations -----------------------------------------
    #
    # VB6 ``frmSQUID`` exposes latch, counter read, DVM read, range, and
    # counter reset as separate commands. Bracketed acquisition needs them
    # separately so one latch cycle can be tied to its three axis replies and
    # so the counter and DVM components survive into the audit record.

    def send_command(self, command: str) -> str:
        """Send a bare command that produces no reply and return it."""
        self._send(command)
        return command

    def initialize_legacy(self) -> tuple[str, ...]:
        commands = ("ACR1", "ACLC", "ACSE", "ACF1", "ACLP")
        for index, command in enumerate(commands):
            if index:
                time.sleep(0.05)
            self._send(command)
        return commands

    def read_legacy_diagnostic(self, axis: str, reading: str):
        axis = str(axis).strip().upper()
        if axis not in ("X", "Y", "Z"):
            raise SquidCommunicationError("A diagnostic reply requires one SQUID axis.")
        if reading == "range":
            self._require_serial().reset_input_buffer()
            self._send(f"{axis}SSR")
            response = self._read_response(self.reply_timeout_s)
            if not response:
                raise SquidCommunicationError("The SQUID range reply is empty.")
            return response
        if reading not in {"count", "dvm"}:
            raise SquidCommunicationError(f"Unknown SQUID diagnostic: {reading!r}.")
        suffix = "C" if reading == "count" else "D"
        self._send(f"{axis}L{suffix}")
        time.sleep(0.12)
        return self._query_float(f"{axis}S{suffix}")

    def clear_and_reset(self, axis: str = "A") -> tuple[str, ...]:
        """VB6 ``frmSQUID.CLP`` + ``frmSQUID.ResetCount``."""
        commands = (f"{axis}CLP", f"{axis}RC")
        for command in commands:
            self._send(command)
        return commands

    def set_range(self, axis: str = "A", range_label: str = "1") -> tuple[str, ...]:
        """VB6 ``frmSQUID.ChangeRange``.

        ``F`` (extended flux-counting range) enables fast-slew first, exactly
        like the legacy form; every other label is a plain control-rate set.
        """
        label = str(range_label).strip().upper() or "1"
        if label == "F":
            commands = (f"{axis}CSE", f"{axis}CR1")
        elif label in {"1", "T", "H", "E"}:
            commands = (f"{axis}CR{label}",)
        else:
            raise SquidCommunicationError(f"Invalid 2G range label: {range_label!r}")
        for command in commands:
            self._send(command)
        return commands

    def latch(
        self,
        axis: str = "A",
        *,
        settle_s: float = 0.0,
        count_hold_s: float | None = None,
        data_hold_s: float | None = None,
    ) -> tuple[str, ...]:
        """VB6 ``frmSQUID.latchVal``: ``LatchCount`` then ``LatchData``.

        The default 0.10 s / 0.12 s pauses match ``LatchCount``/``LatchData``
        in the legacy form; ``settle_s`` maps to the optional ``ReadDelay``
        settle.  Bracketed acquisition always uses the defaults; continuous
        streams may pass shorter holds to raise their sample rate.
        """
        count_hold = self.LATCH_COUNT_HOLD_S if count_hold_s is None else float(count_hold_s)
        data_hold = self.LATCH_DATA_HOLD_S if data_hold_s is None else float(data_hold_s)
        if not (0.0 <= count_hold <= 60.0 and 0.0 <= data_hold <= 60.0):
            raise SquidCommunicationError("Latch hold delays must be within 0..60 s.")
        if settle_s and settle_s > 0:
            time.sleep(float(settle_s))
        self._send(f"{axis}LC")
        time.sleep(count_hold)
        self._send(f"{axis}LD")
        time.sleep(data_hold)
        return (f"{axis}LC", f"{axis}LD")

    def read_axis(self, axis: str, *, range_value: float = 1.0) -> "SquidAxisSample":
        """Read one axis of the latched values, keeping both components.

        VB6 ``getVal`` queries the counter (``<axis>SC``) before the DVM
        (``<axis>SD``) and combines them as ``-data - count * range``.
        """
        name = str(axis).strip().upper()
        if name not in ("X", "Y", "Z"):
            raise SquidCommunicationError(f"Invalid SQUID axis: {axis!r}")
        count_command = f"{name}SC"
        data_command = f"{name}SD"
        counts, count_reply = self._query_value(count_command)
        dvm, data_reply = self._query_value(data_command)
        return SquidAxisSample(
            axis=name,
            counts=counts,
            dvm=dvm,
            range_value=float(range_value),
            count_command=count_command,
            count_reply=count_reply,
            data_command=data_command,
            data_reply=data_reply,
        )

    def read_axis_data(self, axis: str) -> float:
        """Read only the latched DVM (``<axis>SD``) for fast continuous streams."""
        name = str(axis).strip().upper()
        if name not in ("X", "Y", "Z"):
            raise SquidCommunicationError(f"Invalid SQUID axis: {axis!r}")
        return self._query_value(f"{name}SD")[0]

    def read_xyz_raw(self) -> tuple[float, float, float]:
        """Latch once and return the three combined raw axis values."""
        self.latch("A")
        return (
            self.read_axis("X").raw_value,
            self.read_axis("Y").raw_value,
            self.read_axis("Z").raw_value,
        )


class SquidMomentReader:
    def __init__(self) -> None:
        self._client = RawSquidClient()

    @property
    def is_connected(self) -> bool:
        return self._client.is_connected

    @property
    def raw_client(self) -> RawSquidClient:
        """Expose the atomic 2G client for bracketed acquisition."""
        return self._client

    def connect(self, port: str, baudrate: int = 1200) -> None:
        self._client.connect(port, baudrate=baudrate)

    def disconnect(self) -> None:
        self._client.disconnect()

    def take_baseline(self) -> tuple[float, float, float]:
        return self._client.read_xyz_raw()

    def read_moment(
        self,
        calibration: SquidCalibration,
        baseline_raw: tuple[float, float, float] | None,
    ) -> tuple[float, float, float, float]:
        x_raw, y_raw, z_raw = self._client.read_xyz_raw()
        self.last_raw_xyz = (x_raw, y_raw, z_raw)
        bx, by, bz = baseline_raw if baseline_raw is not None else (0.0, 0.0, 0.0)
        x_emu = (x_raw - bx) * calibration.xcal * calibration.range_fact
        y_emu = (y_raw - by) * calibration.ycal * calibration.range_fact
        z_emu = (z_raw - bz) * calibration.zcal * calibration.range_fact
        return x_emu, y_emu, z_emu, _moment_magnitude(x_emu, y_emu, z_emu)


class VacuumCommunicationError(RuntimeError):
    """Raised when the legacy vacuum serial controller does not acknowledge."""


class VacuumController:
    def __init__(
        self,
        *,
        trace: Callable[[str, str, str], None] | None = None,
    ) -> None:
        self._serial: serial.Serial | None = None
        self._valve_connected = False
        self._motor_powered = False
        self._trace = trace
        self._last_command = ""
        self._port = ''
        self._baud = 9600
        self._acknowledgements = []

    @property
    def acknowledgements(self):
        return tuple(dict(item) for item in self._acknowledgements)

    def reset_acknowledgements(self):
        self._acknowledgements.clear()

    def _emit_trace(self, direction: str, payload: str = "", detail: str = "") -> None:
        if self._trace is None:
            return
        try:
            self._trace(str(direction), str(payload), str(detail))
        except Exception:
            # Evidence collection must never change the hardware command path.
            return

    @property
    def is_connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    @property
    def is_enabled(self) -> bool:
        return self._valve_connected and self._motor_powered

    def connect(self, port: str, baudrate: int = 9600) -> None:
        self.disconnect()
        self._port, self._baud = port, baudrate
        self._serial = serial.Serial(
            port=port,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.30,
            write_timeout=0.30,
        )
        self._serial.reset_input_buffer()
        self._serial.reset_output_buffer()
        self._valve_connected = False
        self._motor_powered = False

    def disconnect(self) -> None:
        if self._serial is not None:
            self._serial.close()
            self._serial = None
        self._valve_connected = False
        self._motor_powered = False

    def _require_serial(self) -> serial.Serial:
        if self._serial is None or not self._serial.is_open:
            raise RuntimeError("Vacuum serial port is not connected.")
        return self._serial

    def _send_command(self, command: str) -> None:
        port = self._require_serial()
        try:
            port.rts = True
            port.reset_input_buffer()
            port.reset_output_buffer()
            port.write(b"\r")
            port.flush()
            time.sleep(0.10)
            port.write(command.encode("ascii", errors="ignore"))
            port.flush()
            time.sleep(0.10)
            port.write(b"\r")
            port.flush()
            time.sleep(0.10)
        except Exception as exc:
            self._emit_trace("ERROR", command, f"vacuum write failed: {exc}")
            raise
        self._last_command = str(command)
        self._emit_trace("TX", command, "vacuum command")

    def _read_response(self, timeout_s: float = 0.35) -> str:  # VB6 waits 0.30 s but ignores a timeout; this path raises, so keep margin
        port = self._require_serial()
        deadline = time.monotonic() + timeout_s
        chunks = bytearray()
        terminated = False
        while time.monotonic() < deadline:
            byte = port.read(1)
            if not byte:
                continue
            if byte == b"\r":
                if chunks:
                    terminated = True
                    break
                continue
            chunks.extend(byte)
        response = chunks.decode("ascii", errors="replace").strip()
        if not terminated or not response:
            detail = f"partial reply {response!r}" if response else "no reply"
            error = VacuumCommunicationError(
                f"Timed out waiting for a terminated vacuum response ({detail})."
            )
            self._emit_trace(
                "ERROR", response, f"response to {self._last_command or 'unknown'}: {error}"
            )
            raise error
        self._emit_trace(
            "RX", response, f"vacuum response to {self._last_command or 'unknown'}"
        )
        self._acknowledgements.append({'command': self._last_command, 'reply': response})
        del self._acknowledgements[:-4096]
        return response

    def reset(self) -> None:
        self._send_command("10R00")
        time.sleep(0.20)
        self._send_command("10TFF")
        self._read_response()

    def set_motor_power(self, enabled: bool) -> None:
        self._set_output('pump', enabled, ('E', '10MFF') if enabled else ('D', '10M00'))
        self._motor_powered = enabled

    def set_valve_connect(self, enabled: bool) -> None:
        self._set_output('valve', enabled, ('O', '10VFF') if enabled else ('C', '10V00'))
        self._valve_connected = enabled

    def _set_output(self, output, enabled, commands):
        # VB6 reads one CR-terminated reply after the second command. Require
        # positive acknowledgement before treating that command as successful.
        for command in commands:
            self._send_command(command)
        reply = self._read_response()
        if not vacuum_serial_acknowledged(output, enabled, self._acknowledgements[-1]):
            error = f'Vacuum reply {reply!r} did not positively acknowledge {output} {"ON" if enabled else "OFF"}.'
            self._emit_trace('ERROR', reply, error)
            raise VacuumCommunicationError(error)

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self.set_motor_power(True)
            self.set_valve_connect(True)
        else:
            errors = []
            for action in (self.set_valve_connect, self.set_motor_power):
                try:
                    action(False)
                except Exception as exc:
                    errors.append(str(exc))
            if errors:
                raise VacuumCommunicationError('Vacuum release acknowledgements failed: ' + '; '.join(errors))


def _guarded_lift_motion(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.motion_operation({'action': method.__name__, 'args': list(args), 'kwargs': kwargs}) as observations:
            result = method(self, *args, **kwargs)
            observations.append({'action': method.__name__, 'result': asdict(result)})
            if result.success is not True:
                raise HardwareError(f"Lift {method.__name__} did not reach its verified target.")
            return result
    return wrapped


class _RecoveryStore:
    """Run the binding check and attach inside the family wrapper's operation lock."""

    def __init__(self, store, attach):
        self._store = store
        self._attach = attach

    def __getattr__(self, name):
        return getattr(self._store, name)

    @contextmanager
    def operation_lease(self):
        with self._store.operation_lease():
            self._attach()
            yield


class UpDownController:
    def __init__(self, profile: SettingsProfile, *, safety_store=None) -> None:
        self.profile = profile
        self.motor = MotorSerialClient(config=profile.motion_defaults)
        self._safety_store = safety_store if safety_store is not None else HardwareSafetyStore(default_safety_path())
        self._binding_lock = threading.RLock()
        self._operation_owner = None
        self._observations = None
        self._abort_allowed = False
        self._port = ''
        self._recovery_only = False
        self.held_station = None

    @property
    def operation_active(self):
        return self._operation_owner is not None

    def safety_profile(self, port=None):
        profile = asdict(self.profile)
        profile.pop('path')  # The physical configuration, not its file location.
        return {'helper': APP_ID, 'motor_port': (self._port if port is None else port).upper(), 'configuration': profile}

    @contextmanager
    def motion_operation(self, operation):
        owner = threading.get_ident()
        with self._binding_lock:
            if self._operation_owner is not None:
                if self._operation_owner != owner:
                    raise HardwareSafetyError('The lift is owned by an active diagnostic.')
                nested = True
            else:
                if not self.is_connected:
                    raise HardwareSafetyError('Connect the original lift controller before motion.')
                if self._recovery_only:
                    raise HardwareSafetyError('Select Connect for the lift before moving it.')
                self._operation_owner = owner
                nested = False
        if nested:
            yield self._observations
            return
        try:
            operation = {**operation, 'owner_app': APP_ID}
            operation_scope = (self.held_station.motion_operation(self, operation)
                               if self.held_station is not None and self.held_station.active
                               else motor_diagnostic_operation(self.motor, self.profile.updown_axis, operation, self.safety_profile(), store=self._safety_store))
            with operation_scope as observations:
                self._observations = observations
                self._abort_allowed = True
                try:
                    yield observations
                finally:
                    with self._binding_lock:
                        self._abort_allowed = False
        finally:
            with self._binding_lock:
                self._observations = None
                self._operation_owner = None

    def _open_lift_for_stop(self, binding):
        port = binding.get('motor_port')
        if not isinstance(port, str) or not port:
            raise HardwareSafetyError('The original lift port is missing from the saved operation.')
        if self.safety_profile(port) != binding:
            raise HardwareSafetyError(f'Restore the original lift settings for {port}, then select Recover now.')
        if not self.is_connected or self._port.upper() != port or self._recovery_only:
            try:
                self.motor.open_for_stop(port, baudrate=57600)
            except Exception as exc:
                raise HardwareSafetyError(f'Connect the original lift controller on {port}, then select Recover now.') from exc
            self._port = port
            self._recovery_only = True

    def recover_stopped_in_place(self, *, expected=None):
        with self._binding_lock:
            if self.operation_active:
                raise HardwareSafetyError('Wait for the active scan to settle before recovery.')
            if self.held_station is not None and self.held_station.active:
                if expected is not None:
                    raise HardwareSafetyError('Finish the held vacuum recovery before checking the lift separately.')
                status = describe_pending(APP_ID, self._safety_store)
                if status.kind != 'own' or status.state['token'] != self.held_station.token:
                    raise HardwareSafetyError(status.message)
                self.held_station.verify_lift()
                return self.held_station._publish()

            status = describe_pending(APP_ID, self._safety_store)
            if expected is None:
                if status.kind == 'own' and status.state['family'] == 'motion_diagnostic':
                    expected = status.state
                    if not self.is_connected or self.safety_profile() != expected['profile']:
                        raise HardwareSafetyError('Use Recover now to connect the original lift before recovery.')
                elif status.kind != 'none':
                    raise HardwareSafetyError(status.message)
                elif not self.is_connected:
                    raise HardwareSafetyError('Connect the original lift controller before recovery.')
            profile = expected['profile'] if expected is not None else self.safety_profile()

            def attach():
                if self._safety_store.pending() != expected:
                    raise HardwareSafetyError('The unfinished operation changed. Select Recover now to check it again.')
                if expected is not None:
                    if (expected['family'] != 'motion_diagnostic' or owner_of(expected).app_id != APP_ID
                            or profile.get('helper') != APP_ID or expected['plan'].get('helper', APP_ID) != APP_ID):
                        raise HardwareSafetyError('The saved operation does not match this lift.')
                    self._open_lift_for_stop(profile)
                else:
                    self._safety_store.begin('motion_diagnostic', {
                        'action': 'verify_stopped_in_place', 'owner_app': APP_ID,
                    }, profile)

            store = _RecoveryStore(self._safety_store, attach)
            return recover_motor_diagnostic(self.motor, self.profile.updown_axis, profile, store=store)

    def apply_settings_profile(self, profile: SettingsProfile) -> None:
        with self._binding_lock:
            if self.operation_active or (self.held_station is not None and self.held_station.active):
                raise HardwareSafetyError('Wait for the active lift diagnostic before changing settings.')
            self.profile = profile
            self.motor.config = profile.motion_defaults

    @property
    def is_connected(self) -> bool:
        return self.motor.is_connected

    def connect(self, port: str) -> None:
        with self._binding_lock:
            if self.operation_active:
                raise HardwareSafetyError('Wait for the active lift diagnostic before changing connections.')
            if self.held_station is not None and self.held_station.active:
                status = describe_pending(APP_ID, self._safety_store)
                if status.kind != 'own' or status.state['token'] != self.held_station.token:
                    raise HardwareSafetyError(status.message)
                self.held_station.bind_lift(self, port)
                self.motor.connect(port, baudrate=57600)
                self._port = port
                self._recovery_only = False
                return
            with self._safety_store.operation_lease():
                status = describe_pending(APP_ID, self._safety_store)
                if status.kind != 'none':
                    raise HardwareSafetyError(status.message)
                self.motor.connect(port, baudrate=57600)
                self._port = port
                self._recovery_only = False

    def disconnect(self) -> None:
        with self._binding_lock:
            if self.operation_active or (self.held_station is not None and self.held_station.active):
                raise HardwareSafetyError('Wait for verified scan cleanup before disconnecting the lift.')
            self.motor.disconnect()

    def read_position(self) -> int:
        return self.motor.read_position(self.profile.updown_axis)

    def top_switch_active(self) -> bool:
        return self.motor.check_internal_status(self.profile.updown_axis, TOP_SWITCH_BIT) == 1

    def halt(self) -> None:
        with self._binding_lock:
            if self.operation_active:
                if self._abort_allowed:
                    self.motor.halt(self.profile.updown_axis)
            else:
                self.recover_stopped_in_place()

    def stop(self) -> None:
        with self._binding_lock:
            if self.operation_active:
                if self._abort_allowed:
                    self.motor.stop(self.profile.updown_axis)
            else:
                self.recover_stopped_in_place()

    @_guarded_lift_motion
    def home_to_top(self) -> MoveResult:
        self.motor.home_to_top(self.profile.updown_axis)
        if not self.top_switch_active():
            raise HardwareError('Lift homing did not verify the top switch.')
        position = self.read_position()
        return MoveResult(target=0, final_position=position, success=abs(position) <= POSITION_TOLERANCE_COUNTS)

    @_guarded_lift_motion
    def move_to_raw(self, target: int, velocity: int) -> MoveResult:
        result = self.motor.move_motor(
            self.profile.updown_axis,
            target=target,
            velocity=int(velocity),
            wait_for_stop=True,
            acceleration=96637,
            relative_mode=False,
        )
        success = abs(result.final_position - int(target)) <= POSITION_TOLERANCE_COUNTS
        return MoveResult(target=int(target), final_position=result.final_position, success=success)

    @_guarded_lift_motion
    def jog_relative(self, delta: int, velocity: int) -> MoveResult:
        current = self.read_position()
        result = self.motor.move_motor(
            self.profile.updown_axis,
            target=int(delta),
            velocity=int(velocity),
            wait_for_stop=True,
            acceleration=96637,
            relative_mode=True,
        )
        target = current + int(delta)
        success = abs(result.final_position - target) <= POSITION_TOLERANCE_COUNTS
        return MoveResult(target=target, final_position=result.final_position, success=success)

    @_guarded_lift_motion
    def sample_pickup(self) -> MoveResult:
        return self.motor.sample_pickup(self.profile.updown_axis)

    @_guarded_lift_motion
    def sample_dropoff(self) -> MoveResult:
        return self.motor.sample_dropoff(self.profile.updown_axis)


class ScanWorker(QtCore.QThread):
    point_acquired = QtCore.Signal(object)
    scan_complete = QtCore.Signal(object)
    scan_failed = QtCore.Signal(str)
    log_message = QtCore.Signal(str)

    def __init__(
        self,
        controller: UpDownController,
        squid: SquidMomentReader,
        calibration: SquidCalibration,
        baseline_raw: tuple[float, float, float] | None,
        target_positions: list[int],
        settle_s: float,
        velocity_raw: int,
        sample_height_cm: float,
        counts_per_cm: int,
        target_meas_center_raw: int,
        safe_min_raw: int,
        safe_max_raw: int,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._squid = squid
        self._calibration = calibration
        self._baseline_raw = baseline_raw
        self._target_positions = target_positions
        self._settle_s = settle_s
        self._velocity_raw = velocity_raw
        self._sample_height_cm = sample_height_cm
        self._counts_per_cm = counts_per_cm
        self._target_meas_center_raw = target_meas_center_raw
        self._safe_min_raw = min(safe_min_raw, safe_max_raw)
        self._safe_max_raw = max(safe_min_raw, safe_max_raw)
        self._stop_requested = False

    def request_stop(self) -> None:
        self._stop_requested = True
        try:
            if self._controller.operation_active:
                self._controller.halt()
        except Exception:
            pass

    def _check_abort(self) -> None:
        if self._stop_requested:
            raise RuntimeError("Scan cancelled.")

    def _ensure_bounds(self, target: int) -> None:
        if not (self._safe_min_raw <= target <= self._safe_max_raw):
            raise RuntimeError(
                f"Requested scan target {target:,} is outside the enforced safe range "
                f"[{self._safe_min_raw:,}, {self._safe_max_raw:,}]."
            )

    def run(self) -> None:
        try:
            self._check_abort()
            if (not self._target_positions or isinstance(self._counts_per_cm, bool)
                    or not isinstance(self._counts_per_cm, int) or self._counts_per_cm == 0
                    or not math.isfinite(self._settle_s) or self._settle_s < 0
                    or not math.isfinite(self._sample_height_cm) or self._sample_height_cm <= 0):
                raise HardwareSafetyError('Scan requires targets, nonzero signed position calibration, positive specimen height, and finite nonnegative settling time.')
            for target in self._target_positions:
                self._ensure_bounds(target)
            operation = {"action": "measurement_z_scan", "targets_raw": self._target_positions,
                         "velocity_raw": self._velocity_raw, "settle_s": self._settle_s,
                         "counts_per_cm": self._counts_per_cm, "sample_height_cm": self._sample_height_cm,
                         "safe_min_raw": self._safe_min_raw, "safe_max_raw": self._safe_max_raw,
                         "calibration": asdict(self._calibration), "baseline_raw": self._baseline_raw}
            with self._controller.motion_operation(operation) as observations:
                points: list[ScanPoint] = []
                tolerance = max(POSITION_TOLERANCE_COUNTS, abs(self._counts_per_cm) // 10, 100)
                for index, target in enumerate(self._target_positions, start=1):
                    self._check_abort()
                    self._ensure_bounds(target)
                    self.log_message.emit(f"Scan move {index}/{len(self._target_positions)} to {target:,} raw counts.")
                    result = self._controller.move_to_raw(target, self._velocity_raw)
                    final_position = result.final_position
                    if abs(final_position - target) > tolerance:
                        try:
                            self._controller.halt()
                        except Exception:
                            pass
                        raise RuntimeError(
                            f"Z move did not settle at the requested target. "
                            f"Requested {target:,}, reached {final_position:,}."
                        )
                    if self._controller.top_switch_active() and abs(final_position) > tolerance:
                        try:
                            self._controller.halt()
                        except Exception:
                            pass
                        raise RuntimeError(
                            "Top switch became active away from the expected top region. "
                            "The scan stopped to protect the holder."
                        )
                    self._check_abort()
                    deadline = time.monotonic() + self._settle_s
                    while time.monotonic() < deadline:
                        self._check_abort()
                        time.sleep(min(.05, max(0., deadline - time.monotonic())))
                    self._check_abort()
                    x_emu, y_emu, z_emu, moment_emu = self._squid.read_moment(self._calibration, self._baseline_raw)
                    if not all(math.isfinite(value) for value in (x_emu, y_emu, z_emu, moment_emu)):
                        raise HardwareError('SQUID scan returned a nonfinite calibrated moment.')
                    point = ScanPoint(
                        index=index,
                        raw_position=final_position,
                        z_cm=final_position / self._counts_per_cm,
                        x_emu=x_emu,
                        y_emu=y_emu,
                        z_emu=z_emu,
                        moment_emu=moment_emu,
                    )
                    points.append(point)
                    observations.append({"scan_point": asdict(point)})
                    raw = getattr(self._squid, 'last_raw_xyz', None)
                    if isinstance(raw, tuple) and len(raw) == 3:
                        observations[-1]['raw_xyz'] = list(raw)
                    self.point_acquired.emit(point)
                    self.log_message.emit(
                        f"Scan point {index}: raw={final_position:,}, z={point.z_cm:+.3f} cm, moment={moment_emu:.3e} emu"
                    )
                self._check_abort()
                suggested_z_cm, fit_method = fit_best_measurement_position(points)
                suggested_target_raw = None
                suggested_meas_pos_raw = None
                note = ""
                if suggested_z_cm is not None:
                    suggested_target_raw = int(round(suggested_z_cm * self._counts_per_cm))
                    half_height_counts = int(round(self._sample_height_cm * self._counts_per_cm / 2.0))
                    suggested_meas_pos_raw = suggested_target_raw - half_height_counts
                    if not (self._safe_min_raw <= suggested_target_raw <= self._safe_max_raw):
                        note = (
                            "Best-fit target falls outside the enforced safety range; "
                            "review the scan window before applying it."
                        )
                result = (
                    ScanResult(
                        points=points,
                        suggested_z_cm=suggested_z_cm,
                        suggested_target_raw=suggested_target_raw,
                        suggested_meas_pos_raw=suggested_meas_pos_raw,
                        fit_method=fit_method,
                        note=note,
                    )
                )
            self._check_abort()
            self.scan_complete.emit(result)
        except Exception as exc:
            self.scan_failed.emit(str(exc))


class _UpDownVacuumSession(VacuumHoldSession):
    lift_verified = False

    def verify_lift(self):
        samples = super().verify_lift()
        self.lift_verified = bool(samples)
        return samples


class UpDownSafety(SafetyLifecycle):
    def __init__(self, controller, vacuum, squid, *, stop_workers):
        self.controller = controller
        self.vacuum = vacuum
        self.squid = squid
        self.store = controller._safety_store
        self.session = _UpDownVacuumSession(vacuum, store=self.store, helper=APP_ID)
        controller.held_station = self.session
        self._verification_message = ''
        self.vacuum_off_verified = False
        super().__init__(APP_ID, store=self.store, recover_own=self._recover_own,
                         release_held=self._release_held, is_holding=lambda: self.session.active,
                         stop_workers=stop_workers)

    def check(self, method):
        self._verification_message = ''
        result = method()
        if result.ok and self._verification_message:
            return replace(result, message=self._verification_message)
        return result

    def prepare_lift_output(self):
        if not self.session.active:
            return self.prepare_output()
        # A vacuum hold initiated here deliberately shares its journal with lift
        # motion. Preserve the specimen grip throughout that work.
        status = describe_pending(APP_ID, self.store)
        if status.kind == 'none':
            return SafeStateResult(False, 'held', 'The saved vacuum hold could not be found. Keep the vacuum on.', True)
        if status.kind != 'own':
            return SafeStateResult(False, status.kind, status.message)
        if status.state['token'] != self.session.token or status.state['profile'] != self.session.profile:
            return SafeStateResult(False, 'held', 'The lift or vacuum settings changed. Use Recover now before moving the lift.', True)
        if self.session.faulted:
            return SafeStateResult(False, 'held', 'Vacuum recovery is pending. Use Recover now before moving the lift.', True)
        return SafeStateResult(True, 'joint', 'Vacuum grip stays on during lift motion.')

    def command_vacuum(self, enabled):
        self.vacuum_off_verified = False
        self.session.operation = {'action': 'updown_vacuum_hold', 'owner_app': APP_ID}
        try:
            self.session.start(self.controller, enabled=enabled)
        except Exception:
            if not self.session.active:
                self.session._release()
            raise
        self.vacuum_off_verified = not enabled

    def verify_lift(self):
        status = describe_pending(APP_ID, self.store)
        if status.kind != 'none' and not self.session.active:
            return self.recover_now()
        try:
            self.controller.recover_stopped_in_place()
        except Exception as exc:
            return SafeStateResult(False, 'own', f'Lift stop unverified. Vacuum was left as it was. {exc}', True)
        return SafeStateResult(True, 'none', 'Lift stop verified. Vacuum was left as it was.')

    def _recover_own(self, expected):
        if expected['family'] == 'motion_diagnostic':
            try:
                self.controller.recover_stopped_in_place(expected=expected)
            except Exception as exc:
                if isinstance(exc, HardwareSafetyError) and str(exc).startswith('Another process is updating'):
                    raise
                port = expected['profile'].get('motor_port', 'the original port')
                raise HardwareSafetyError(f'Lift stop unverified on {port}. Vacuum was left as it was. {exc}') from exc
            self._verification_message = 'Lift stop verified. Vacuum was left as it was.'
        elif expected['family'] == 'station_diagnostic':
            self._recover_vacuum(expected)
        else:
            raise HardwareSafetyError('Use the original instrument panel to recover this operation.')

    def _release_held(self):
        self._recover_vacuum(self.store.pending())

    def _recover_vacuum(self, expected):
        session = self.session
        self.vacuum_off_verified = session.lift_verified = False
        binding = (expected or {}).get('profile', {}).get('resources', {})
        if not isinstance(binding, dict) or not isinstance(binding.get('vacuum'), dict):
            raise HardwareSafetyError('The saved lift and vacuum settings could not be confirmed.')
        lift_binding = binding.get('lift')
        vacuum = binding['vacuum']
        port = vacuum.get('port')

        def attach():
            current = self.store.pending()
            if (current is None or current != expected or current['family'] != 'station_diagnostic'
                    or owner_of(current).app_id != APP_ID or current['profile'].get('helper') != APP_ID
                    or current['plan'].get('helper', APP_ID) != APP_ID
                    or (session.active and (session.token != current['token'] or session.profile != current['profile']))):
                raise HardwareSafetyError('The saved vacuum operation changed. Check the banner and select Recover now.')
            baud = vacuum.get('baud')
            if (not isinstance(port, str) or not port or type(baud) is not int or baud <= 0
                    or vacuum_binding(self.vacuum, port, baud) != vacuum):
                raise HardwareSafetyError('Restore the original vacuum controller settings.')
            if 'lift' in binding:
                if not isinstance(lift_binding, dict):
                    raise HardwareSafetyError('Restore the original participating lift settings.')
                if session.active and session._lift is not self.controller:
                    raise HardwareSafetyError('The participating lift could not be confirmed. Keep the vacuum on.')
                self.controller._open_lift_for_stop(lift_binding)
            if not self.vacuum.is_connected or vacuum_binding(self.vacuum) != vacuum:
                try:
                    self.vacuum.connect(port, baudrate=baud)
                except Exception as exc:
                    raise HardwareSafetyError(f'Connect the original vacuum controller on {port}, then select Recover now.') from exc

        with self.controller._binding_lock:
            if self.controller.operation_active:
                raise HardwareSafetyError('Wait for the scan to stop before checking the lift and vacuum.')
            try:
                if session.active:
                    attach()  # The held session still has the operation lock.
                else:
                    session.store = _RecoveryStore(self.store, attach)
                session.recover(self.controller if 'lift' in binding else None)
            except Exception as exc:
                if isinstance(exc, HardwareSafetyError) and str(exc).startswith('Another process is updating'):
                    raise
                vacuum_label = f'Vacuum off unverified on {port}.' if port else 'Vacuum off unverified.'
                raise HardwareSafetyError(f'{self._lift_summary(binding)} {vacuum_label} {exc}') from exc
            finally:
                session.store = self.store
        self.vacuum_off_verified = True
        self._verification_message = f'{self._lift_summary(binding)} Vacuum off acknowledged.'

    def _lift_summary(self, binding):
        if 'lift' not in binding:
            return 'No lift participated in the vacuum hold.'
        return 'Lift stop verified.' if self.session.lift_verified else 'Lift stop unverified.'

    def closeout(self, *, workers_stopped=False):
        self._verification_message = ''
        result = super().closeout(workers_stopped=workers_stopped)
        if not result.can_close:
            return result
        if self._verification_message and result.message == 'Outputs verified off.':
            result = replace(result, message=self._verification_message)
        errors = []
        for name, device in (('Lift', self.controller), ('Vacuum', self.vacuum), ('SQUID', self.squid)):
            try:
                device.disconnect()
            except Exception as exc:
                errors.append(f'{name} disconnect failed. {exc}')
        if errors:
            return CloseoutResult(False, False, ' '.join([result.message, *errors]))
        return result


class _UpDownCloseoutGuard(CloseoutGuard):
    @QtCore.Slot(object)
    def _closeout_finished(self, result):
        super()._closeout_finished(result)
        if not self._closing:
            self._window._resume_after_close_cancel(result)


def _prepare_lift_output(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        if self._scan_worker is not None:
            self._append('Wait for the scan to stop before moving the lift again.')
            return
        self._run_safety(self._safety.prepare_lift_output, lambda: method(self, *args, **kwargs))
    return guarded


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("updownWindow")
        self.setWindowTitle("RapidPy Up/Down Control")
        self._settings = load_settings()
        self.settings_profile = self._load_profile(Path(self._settings.settings_path))
        self.controller = UpDownController(self.settings_profile)
        self.squid = SquidMomentReader()
        self.vacuum = VacuumController()
        self._safety = UpDownSafety(self.controller, self.vacuum, self.squid, stop_workers=self._stop_workers)
        self._vacuum_session = self._safety.session
        self._vacuum_command_known = False
        self._calibration = read_calibration_from_settings(self.settings_profile.path)
        self._baseline_raw: tuple[float, float, float] | None = None
        self._scan_worker: ScanWorker | None = None
        self._close_after_cleanup = False
        self._startup_pending = True
        self._startup_scheduled = False
        self._safety_busy = False
        self._after_safety = None
        self._scan_points: list[ScanPoint] = []
        self._plot_suggested_z_cm: float | None = None
        self._plot_suggested_target_raw: int | None = None
        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(500)
        self._poll_timer.timeout.connect(self._poll_live_state)
        self._suppress_speed_confirm = False
        self._last_confirmed_speed = 0
        self._last_live_raw: int | None = None
        self._pending_meas_pos_suggestion: int | None = None
        self._motion_fault_message = ""
        self._build_ui()
        self._safety_runner = LifecycleRunner(self)
        self._safety_runner.finished.connect(self._safety_finished)
        self._close_guard = _UpDownCloseoutGuard(self, self._safety, banner=self._safety_banner, log=self._append)
        self._apply_local_style()
        self._configure_accessibility()
        self.setMinimumSize(1160, 740)
        self.resize(1440, 880)
        self._fit_to_screen()
        self._refresh_ports()
        self._populate_squid_ports()
        self._load_settings_into_widgets()
        self._apply_profile_to_ui(reset_motion=True)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if not self._startup_scheduled:
            self._startup_scheduled = True
            QtCore.QTimer.singleShot(0, self, self._start_safety_check)

    def _start_safety_check(self):
        if self._startup_pending and not self._close_after_cleanup:
            self._run_safety(self._safety.startup, startup=True)

    def _safety_available(self):
        if self._startup_pending or self._safety_busy or self._close_after_cleanup:
            self._append('Wait for the lift and vacuum safety check to finish.')
            return False
        return True

    def _run_safety(self, method, after=None, *, startup=False):
        if not startup and not self._safety_available():
            return False
        self._safety_busy = True
        self._after_safety = after
        self._poll_timer.stop()
        self._safety_banner.recover_button.setEnabled(False)
        self._safety_line.setText('Checking lift and vacuum safety…')
        self._safety_runner.start(lambda: self._safety.check(method))
        return True

    @QtCore.Slot(object)
    def _safety_finished(self, result):
        startup = self._startup_pending
        self._startup_pending = self._safety_busy = False
        after, self._after_safety = self._after_safety, None
        if self._close_after_cleanup:
            return
        if isinstance(result, Exception):
            result = SafeStateResult(False, 'error', f'Outputs NOT verified off. {result}')
        self._safety_banner.recover_button.setEnabled(True)
        self._safety_banner.show_status(result)
        self._safety_line.setText(result.message)
        self._append(result.message)
        if startup and result.kind == "live":
            self.centralWidget().setEnabled(False)
            return
        if self._safety.vacuum_off_verified:
            self._update_vacuum_visual(False, known=True)
        elif self._station_outputs_held() and self._vacuum_session.faulted:
            self._update_vacuum_visual(True, known=False)
        self._update_connections_status()
        if after is not None and result.ok:
            after()
        self._poll_timer.start()
        if startup and result.ok and not self._safety._verification_message:
            QtCore.QTimer.singleShot(350, self, self._autodetect_squid_port)

    def _recover_now(self):
        if self._scan_worker is not None:
            self._append('Stop the scan and wait for it to finish before recovery.')
            return
        self._run_safety(self._safety.recover_now)

    def _stop_workers(self):
        self._poll_timer.stop()
        if self._scan_worker is not None:
            if self._scan_worker.isRunning():
                self._scan_worker.request_stop()
            return False
        return not self._safety_busy and not self.controller.operation_active

    def _resume_after_close_cancel(self, result):
        self._close_after_cleanup = False
        self._startup_pending = False
        self._safety_banner.recover_button.setEnabled(True)
        self._safety_line.setText(str(result) if isinstance(result, Exception) else result.message)
        if self._safety.vacuum_off_verified:
            self._update_vacuum_visual(False, known=True)
        self._poll_timer.start()
        self._poll_live_state()

    def _load_profile(self, path: Path) -> SettingsProfile:
        try:
            return _load_settings_profile(path)
        except Exception:
            default = _default_settings_path()
            fallback = default if default.exists() else path
            if fallback.exists():
                return _load_settings_profile(fallback)
            return SettingsProfile(
                path=fallback,
                motion_defaults=MotorControllerConfig(),
                updown_axis=MotorAxisConfig(name="UpDown", motor_id=3, address=16),
                updown_motor_1cm=10000,
                zero_pos=-50_000,
                meas_pos=30000,
                af_pos=-42_500,
                irm_pos=-36_000,
                scoil_pos=-22_700,
                floor_pos=-148_955,
                sample_bottom=425000,
                sample_top=582500,
                sample_height_counts=157500,
            )

    def _fit_to_screen(self, screen=None) -> None:
        screen = screen or self.screen() or QtWidgets.QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        width, height = max(1, min(1720, int(area.width() * .92))), max(1, min(940, int(area.height() * .9)))
        self.setMinimumSize(min(800, width), min(620, height))
        self.setMaximumSize(area.width(), area.height())  # may grow to the work area
        self.resize(width, height)
        self._set_compact_layout(width < COMPACT_LAYOUT_THRESHOLD)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, '_columns'):
            self._set_compact_layout(self.width() < COMPACT_LAYOUT_THRESHOLD)

    def _set_compact_layout(self, compact):
        if self._compact_layout == compact:
            return
        self._compact_layout = compact
        if compact:
            self._header_layout.setDirection(QtWidgets.QBoxLayout.Direction.TopToBottom)
            for title, widget in zip(
                ('Connections && Status', 'Settings && Console', 'Axis Profile', 'Motion && Scan'),
                (self._header, *self._columns),
            ):
                page = QtWidgets.QScrollArea()
                page.setWidgetResizable(True)
                page.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
                page.setWidget(widget)
                self._compact_pages.append(page)
                self._compact_tabs.addTab(page, title)
            self._shell_host.hide()
            self._compact_tabs.show()
        else:
            for page in self._compact_pages:
                page.takeWidget()
            while self._compact_tabs.count():
                self._compact_tabs.removeTab(0)
            self._header_layout.setDirection(QtWidgets.QBoxLayout.Direction.LeftToRight)
            self._outer_layout.insertWidget(0, self._header)
            self._header.show()
            for idx, widget in enumerate(self._columns):
                stretch = 2 if idx == 1 else (1 if idx == 2 else 0)
                self._shell_layout.addWidget(widget, stretch)
                widget.show()
            for page in self._compact_pages:
                page.deleteLater()
            self._compact_pages = []
            self._compact_tabs.hide()
            self._shell_host.show()

    def _build_ui(self) -> None:
        exit_action = self.menuBar().addMenu('File').addAction('Exit')
        exit_action.setShortcut(QtGui.QKeySequence.StandardKey.Quit)
        exit_action.triggered.connect(self.close)
        root = QtWidgets.QWidget(self)
        self._glass_header = install_glass_shell(
            self,
            root,
            title="Up/Down Axis Control",
            subtitle="Vertical Z-axis positioning, top-switch safety monitoring, vacuum hold, and SQUID Z-profile optimization.",
            badge="UP/DOWN Z",
            margins=8,
        )
        if self._glass_header.layout() is not None:
            self._glass_header.layout().setContentsMargins(14, 7, 12, 7)
            assets_dir = asset_directory(
                "updown_control_assets",
                Path(__file__).resolve().parent.parent / "assets",
            )
            app_icon = load_app_icon("updown_control_icon.png", assets_dir)
            if not app_icon.isNull():
                mark = QtWidgets.QLabel()
                mark.setPixmap(app_icon.pixmap(30, 30))
                mark.setFixedSize(32, 32)
                mark.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self._glass_header.layout().insertWidget(0, mark)
        _set_semantic_chip(
            self._glass_header.status_chip,
            "Hardware disconnected",
            "unavailable",
            accessible_name="Up/Down system status",
        )

        outer = QtWidgets.QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        self._safety_banner = SafetyBanner(self)
        self._safety_banner.label.setWordWrap(True)
        self._safety_banner.recover_requested.connect(self._recover_now)
        outer.addWidget(self._safety_banner)
        self._safety_line = QtWidgets.QLabel('Checking for unfinished operations…')
        self._safety_line.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._safety_line.setWordWrap(True)
        outer.addWidget(self._safety_line)

        header = QtWidgets.QFrame()
        header.setObjectName("card")
        header_layout = QtWidgets.QHBoxLayout(header)
        self._header_layout = header_layout
        header_layout.setContentsMargins(12, 8, 12, 8)
        header_layout.setSpacing(10)

        # Left half of top band: Live Z Telemetry & Safety Envelope (highest visual priority)
        telemetry_box = QtWidgets.QWidget()
        telemetry_box.setObjectName("columnHost")
        header_status = QtWidgets.QVBoxLayout(telemetry_box)
        header_status.setObjectName("headerStatusHost")
        header_status.setContentsMargins(0, 0, 0, 0)
        header_status.setSpacing(5)

        telemetry_eyebrow = QtWidgets.QLabel("LIVE Z TELEMETRY & SAFETY")
        telemetry_eyebrow.setObjectName("sectionEyebrow")
        header_status.addWidget(telemetry_eyebrow)

        hero_row = QtWidgets.QHBoxLayout()
        hero_row.setContentsMargins(0, 0, 0, 0)
        hero_row.setSpacing(7)

        hero_card = QtWidgets.QFrame()
        hero_card.setObjectName("liveHeroCard")
        hero_card_layout = QtWidgets.QVBoxLayout(hero_card)
        hero_card_layout.setContentsMargins(10, 5, 10, 5)
        hero_card_layout.setSpacing(1)
        hero_cap = QtWidgets.QLabel("LIVE Z POSITION")
        hero_cap.setObjectName("kpiCaption")
        self.current_position_pill = QtWidgets.QLabel("Z disconnected")
        self.current_position_pill.setObjectName("heroPosition")
        self.current_position_pill.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        sub_metrics = QtWidgets.QHBoxLayout()
        sub_metrics.setContentsMargins(0, 0, 0, 0)
        sub_metrics.setSpacing(10)
        self.live_cm_label = QtWidgets.QLabel("Z -- cm")
        self.live_cm_label.setObjectName("heroCm")
        self.live_raw_label = QtWidgets.QLabel("Raw --")
        self.live_raw_label.setObjectName("heroRaw")
        sub_metrics.addWidget(self.live_cm_label)
        sub_metrics.addWidget(self.live_raw_label)
        sub_metrics.addStretch(1)
        hero_card_layout.addWidget(hero_cap)
        hero_card_layout.addWidget(self.current_position_pill)
        hero_card_layout.addLayout(sub_metrics)
        hero_row.addWidget(hero_card, 5)

        kpi_col = QtWidgets.QGridLayout()
        kpi_col.setContentsMargins(0, 0, 0, 0)
        kpi_col.setHorizontalSpacing(6)
        kpi_col.setVerticalSpacing(5)

        self.top_switch_pill = QtWidgets.QLabel()
        self.top_switch_pill.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.top_switch_pill.setMinimumHeight(26)
        _set_semantic_chip(
            self.top_switch_pill,
            "Z TOP --",
            "unavailable",
            accessible_name="Z-axis top switch status",
        )

        self.meas_pos_pill = self._make_pill("MeasPos --")
        self.live_target_label = self._make_pill("Target --")
        for pill in (self.meas_pos_pill, self.live_target_label):
            pill.setMinimumWidth(134)
            pill.setMinimumHeight(26)

        kpi_col.addWidget(self.top_switch_pill, 0, 0, 1, 2)
        kpi_col.addWidget(self.meas_pos_pill, 1, 0)
        kpi_col.addWidget(self.live_target_label, 1, 1)
        kpi_col.setColumnStretch(0, 1)
        kpi_col.setColumnStretch(1, 1)
        hero_row.addLayout(kpi_col, 6)
        header_status.addLayout(hero_row, 1)

        self.safety_label = QtWidgets.QLabel()
        self.safety_label.setObjectName("safetyBanner")
        self.safety_label.setWordWrap(True)
        header_status.addWidget(self.safety_label, 0)
        header_layout.addWidget(telemetry_box, 11)

        # Right half of top band: Hardware Connections
        connections_panel = self._build_connections_panel()
        header_layout.addWidget(connections_panel, 10)

        outer.addWidget(header)
        apply_glass_shadow(header, blur=24, offset_y=5, alpha=26)

        self._header = header
        self._outer_layout = outer
        self._shell_host = QtWidgets.QWidget()
        shell = QtWidgets.QHBoxLayout(self._shell_host)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(8)
        outer.addWidget(self._shell_host, 1)
        self._shell_layout = shell
        self._compact_tabs = QtWidgets.QTabWidget()
        self._compact_tabs.hide()
        outer.addWidget(self._compact_tabs, 1)
        self._compact_layout = False
        self._compact_pages = []

        left_host = QtWidgets.QWidget()
        left_host.setObjectName("columnHost")
        left_host.setMinimumWidth(240)
        left_host.setMaximumWidth(332)
        left_host_layout = QtWidgets.QVBoxLayout(left_host)
        left_host_layout.setContentsMargins(0, 0, 0, 0)
        left_host_layout.setSpacing(8)
        shell.addWidget(left_host)

        center_host = QtWidgets.QWidget()
        center_host.setObjectName("columnHost")
        center_host.setMinimumWidth(420)
        center_layout = QtWidgets.QVBoxLayout(center_host)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(8)
        shell.addWidget(center_host, 2)

        right_host = QtWidgets.QWidget()
        right_host.setObjectName("columnHost")
        right_host.setMinimumWidth(504)
        right_host.setMaximumWidth(664)
        right_layout = QtWidgets.QVBoxLayout(right_host)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(8)
        right_top = QtWidgets.QHBoxLayout()
        right_top.setContentsMargins(0, 0, 0, 0)
        right_top.setSpacing(8)
        right_layout.addLayout(right_top, 1)
        shell.addWidget(right_host, 1)
        self._columns = (left_host, center_host, right_host)

        motion_host = QtWidgets.QWidget()
        motion_host.setObjectName("columnHost")
        motion_host.setMinimumWidth(252)
        motion_host.setMaximumWidth(328)
        motion_layout = QtWidgets.QVBoxLayout(motion_host)
        motion_layout.setContentsMargins(0, 0, 0, 0)
        motion_layout.setSpacing(8)
        right_top.addWidget(motion_host, 1)

        scan_host = QtWidgets.QWidget()
        scan_host.setObjectName("columnHost")
        scan_host.setMinimumWidth(244)
        scan_host.setMaximumWidth(328)
        scan_layout = QtWidgets.QVBoxLayout(scan_host)
        scan_layout.setContentsMargins(0, 0, 0, 0)
        scan_layout.setSpacing(8)
        right_top.addWidget(scan_host, 1)

        self._build_settings_card(left_host_layout)
        self._build_console_card(left_host_layout)
        self._build_profile_card(center_layout)
        self._build_motion_card(motion_layout)
        self._build_scan_card(scan_layout)
        self._glass_header.trailing.addWidget(self.scan_stop_btn)

        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage("Hardware disconnected — select COM ports to connect Motor, SQUID, or Vacuum.")

    def _build_connections_panel(self) -> QtWidgets.QFrame:
        panel = QtWidgets.QFrame()
        panel.setObjectName("livePanel")
        layout = QtWidgets.QGridLayout(panel)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setHorizontalSpacing(6)
        layout.setVerticalSpacing(4)

        section_hdr = QtWidgets.QLabel("HARDWARE CONNECTIONS")
        section_hdr.setObjectName("sectionEyebrow")
        layout.addWidget(section_hdr, 0, 0, 1, 5)

        self.motor_port_combo = ContentComboBox()
        self.motor_port_combo.setEditable(True)
        self.squid_port_combo = ContentComboBox()
        self.squid_port_combo.setEditable(True)
        self.vacuum_port_combo = ContentComboBox()
        self.vacuum_port_combo.setEditable(True)
        self.refresh_ports_btn = QtWidgets.QPushButton("Refresh")
        self.connect_motor_btn = QtWidgets.QPushButton("Connect")
        self.connect_motor_btn.setObjectName("accent")
        self.disconnect_motor_btn = QtWidgets.QPushButton("Disconnect")
        self.connect_squid_btn = QtWidgets.QPushButton("Connect")
        self.disconnect_squid_btn = QtWidgets.QPushButton("Disconnect")
        self.vacuum_connect_btn = QtWidgets.QPushButton("Connect")
        self.vacuum_disconnect_btn = QtWidgets.QPushButton("Disconnect")
        self.vacuum_toggle_btn = QtWidgets.QPushButton("Vacuum OFF")
        self.vacuum_toggle_btn.setCheckable(True)
        self.vacuum_toggle_btn.setProperty("vacuumActive", False)

        for widget in (
            self.motor_port_combo,
            self.squid_port_combo,
            self.vacuum_port_combo,
            self.refresh_ports_btn,
            self.connect_motor_btn,
            self.disconnect_motor_btn,
            self.connect_squid_btn,
            self.disconnect_squid_btn,
            self.vacuum_connect_btn,
            self.vacuum_disconnect_btn,
            self.vacuum_toggle_btn,
        ):
            widget.setFixedHeight(26)

        for combo in (self.motor_port_combo, self.squid_port_combo, self.vacuum_port_combo):
            combo.setMinimumWidth(78)

        self.connect_motor_btn.setMinimumWidth(70)
        self.disconnect_motor_btn.setMinimumWidth(78)
        self.connect_squid_btn.setMinimumWidth(70)
        self.disconnect_squid_btn.setMinimumWidth(78)
        self.vacuum_connect_btn.setMinimumWidth(70)
        self.vacuum_disconnect_btn.setMinimumWidth(78)
        self.refresh_ports_btn.setMinimumWidth(88)
        self.vacuum_toggle_btn.setMinimumWidth(88)

        motor_label = QtWidgets.QLabel("Motor")
        squid_label = QtWidgets.QLabel("SQUID")
        vacuum_label = QtWidgets.QLabel("Vacuum")
        for label in (motor_label, squid_label, vacuum_label):
            label.setMinimumWidth(46)

        # Aligned columns: Label | Port | Connect | Disconnect | Row action
        layout.addWidget(motor_label, 1, 0)
        layout.addWidget(self.motor_port_combo, 1, 1)
        layout.addWidget(self.connect_motor_btn, 1, 2)
        layout.addWidget(self.disconnect_motor_btn, 1, 3)
        layout.addWidget(self.refresh_ports_btn, 1, 4)

        layout.addWidget(squid_label, 2, 0)
        layout.addWidget(self.squid_port_combo, 2, 1)
        layout.addWidget(self.connect_squid_btn, 2, 2)
        layout.addWidget(self.disconnect_squid_btn, 2, 3)
        self._squid_baud_badge = QtWidgets.QLabel(f"{int(self._settings.squid_baud)} baud")
        self._squid_baud_badge.setObjectName("kpiCaption")
        self._squid_baud_badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._squid_baud_badge, 2, 4)

        layout.addWidget(vacuum_label, 3, 0)
        layout.addWidget(self.vacuum_port_combo, 3, 1)
        layout.addWidget(self.vacuum_connect_btn, 3, 2)
        layout.addWidget(self.vacuum_disconnect_btn, 3, 3)
        layout.addWidget(self.vacuum_toggle_btn, 3, 4)

        footer_row = QtWidgets.QHBoxLayout()
        footer_row.setContentsMargins(0, 2, 0, 0)
        footer_row.setSpacing(6)
        self.connections_status = QtWidgets.QLabel()
        self.connections_status.setObjectName("tableHint")
        self.connections_status.setWordWrap(True)
        self.recover_vacuum_btn = QtWidgets.QPushButton("Recover Held Vacuum / Lift Outputs")
        self.recover_vacuum_btn.setObjectName("recoveryBtn")
        self.recover_vacuum_btn.setFixedHeight(26)
        self.recover_vacuum_btn.clicked.connect(self._recover_vacuum_station)
        footer_row.addWidget(self.connections_status, 1)
        footer_row.addWidget(self.recover_vacuum_btn, 0)
        layout.addLayout(footer_row, 4, 0, 1, 5)
        layout.setColumnStretch(1, 1)

        self.refresh_ports_btn.clicked.connect(self._refresh_ports)
        self.connect_motor_btn.clicked.connect(self._connect_motor)
        self.disconnect_motor_btn.clicked.connect(self._disconnect_motor)
        self.connect_squid_btn.clicked.connect(self._connect_squid)
        self.disconnect_squid_btn.clicked.connect(self._disconnect_squid)
        self.vacuum_connect_btn.clicked.connect(self._connect_vacuum)
        self.vacuum_disconnect_btn.clicked.connect(self._disconnect_vacuum)
        self.vacuum_toggle_btn.toggled.connect(self._toggle_vacuum)

        return panel

    def _build_settings_card(self, parent: QtWidgets.QVBoxLayout) -> None:
        card, layout = self._build_card(
            "Settings & References",
            "Profile file, MeasPos, and VB6 Z markers.",
            compact_subtitle=True,
        )
        card.setProperty("panelRole", "settings")
        layout.setVerticalSpacing(4)
        layout.setHorizontalSpacing(6)
        self.settings_path_edit = QtWidgets.QLineEdit(str(self.settings_profile.path))
        self.settings_path_edit.setPlaceholderText("Path to Paleomag_v3.INI or JSON settings")
        self.settings_browse_btn = QtWidgets.QPushButton("Browse")
        self.settings_reload_btn = QtWidgets.QPushButton("Reload")
        self.save_settings_btn = QtWidgets.QPushButton("Save File")
        self.save_settings_btn.setObjectName("accent")

        self.meas_pos_spin = QtWidgets.QSpinBox()
        self.meas_pos_spin.setRange(-2_000_000_000, 2_000_000_000)
        self.apply_suggestion_btn = QtWidgets.QPushButton("Use Suggestion")
        self.apply_suggestion_btn.setObjectName("secondaryTint")
        self.apply_suggestion_btn.setEnabled(False)
        self.assumed_target_label = QtWidgets.QLabel()
        self.assumed_target_label.setObjectName("tableHint")
        self.assumed_target_label.setWordWrap(True)
        self.assumed_target_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum
        )
        self.reference_positions_label = QtWidgets.QLabel()
        self.reference_positions_label.setObjectName("tableHint")
        self.reference_positions_label.setWordWrap(True)
        self.reference_positions_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum
        )

        for widget in (
            self.settings_path_edit,
            self.settings_browse_btn,
            self.settings_reload_btn,
            self.save_settings_btn,
            self.meas_pos_spin,
            self.apply_suggestion_btn,
        ):
            widget.setFixedHeight(25)

        layout.addRow(self.settings_path_edit)
        settings_btn_row = QtWidgets.QHBoxLayout()
        settings_btn_row.setContentsMargins(0, 0, 0, 0)
        settings_btn_row.setSpacing(6)
        settings_btn_row.addWidget(self.settings_browse_btn, 1)
        settings_btn_row.addWidget(self.settings_reload_btn, 1)
        layout.addRow(self._layout_widget(settings_btn_row))

        divider = QtWidgets.QFrame()
        divider.setObjectName("divider")
        layout.addRow(divider)

        layout.addRow("MeasPos", self.meas_pos_spin)
        layout.addRow(self.assumed_target_label)
        layout.addRow(self.reference_positions_label)
        save_row = QtWidgets.QHBoxLayout()
        save_row.setContentsMargins(0, 2, 0, 0)
        save_row.setSpacing(6)
        save_row.addWidget(self.apply_suggestion_btn, 1)
        save_row.addWidget(self.save_settings_btn, 1)
        layout.addRow(self._layout_widget(save_row))
        card.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Maximum)
        parent.addWidget(card, 0)

        self.settings_browse_btn.clicked.connect(self._browse_settings_path)
        self.settings_reload_btn.clicked.connect(self._reload_settings_profile)
        self.save_settings_btn.clicked.connect(self._save_settings_file)
        self.apply_suggestion_btn.clicked.connect(self._apply_scan_suggestion)
        self.meas_pos_spin.valueChanged.connect(self._update_assumed_target_text)

    def _build_profile_card(self, parent: QtWidgets.QVBoxLayout) -> None:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        header_row = QtWidgets.QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)
        title = QtWidgets.QLabel("Magnetometer Z Profile")
        title.setObjectName("consoleTitle")
        hint = QtWidgets.QLabel("Click marker to set target · Double-click to move")
        hint.setObjectName("subtitle")
        header_row.addWidget(title)
        header_row.addStretch(1)
        header_row.addWidget(hint)

        self.profile_scene = VerticalProfileWidget()
        self.profile_caption = QtWidgets.QLabel()
        self.profile_caption.setObjectName("tableHint")
        self.profile_caption.setWordWrap(True)

        layout.addLayout(header_row)
        layout.addWidget(self.profile_scene, 1)
        layout.addWidget(self.profile_caption)
        parent.addWidget(card, 1)

        self.profile_scene.targetSelected.connect(self._profile_target_selected)
        self.profile_scene.targetActivated.connect(self._profile_target_activated)

    def _build_motion_card(self, parent: QtWidgets.QVBoxLayout) -> None:
        card, layout = self._build_card(
            "Velocity & Jog",
            "Raw-count Z motion with live cm estimates.",
            compact_subtitle=True,
        )
        self.z_velocity_spin = QtWidgets.QSpinBox()
        self.z_velocity_spin.setRange(1, 50_000_000)
        self.z_velocity_spin.setSingleStep(100_000)
        self.z_velocity_spin.setGroupSeparatorShown(True)
        self.z_velocity_spin.setFixedHeight(26)
        self.z_velocity_estimate = QtWidgets.QLabel()
        self.z_velocity_estimate.setObjectName("tableHint")
        self.z_velocity_estimate.setWordWrap(True)

        self.jog_step_spin = QtWidgets.QSpinBox()
        self.jog_step_spin.setRange(1, 2_000_000_000)
        self.jog_step_spin.setSingleStep(100)
        self.jog_step_spin.setGroupSeparatorShown(True)
        self.jog_step_spin.setFixedHeight(26)
        self.jog_step_estimate = QtWidgets.QLabel()
        self.jog_step_estimate.setObjectName("tableHint")
        self.jog_step_estimate.setWordWrap(True)

        self.target_raw_spin = QtWidgets.QSpinBox()
        self.target_raw_spin.setRange(-2_000_000_000, 2_000_000_000)
        self.target_raw_spin.setGroupSeparatorShown(True)
        self.target_raw_spin.setFixedHeight(26)
        self.target_raw_hint = QtWidgets.QLabel()
        self.target_raw_hint.setObjectName("tableHint")
        self.target_raw_hint.setWordWrap(True)

        self.move_target_btn = QtWidgets.QPushButton("Go Target")
        self.move_target_btn.setObjectName("accent")
        self.move_meas_btn = QtWidgets.QPushButton("Move To Meas Target")
        self.home_top_btn = QtWidgets.QPushButton("Home To Top")
        self.recover_stop_btn = QtWidgets.QPushButton("Recover: Verify Stopped In Place")
        self.recover_stop_btn.setObjectName("recoveryBtn")
        self.recover_stop_btn.clicked.connect(self._recover_lift_stop)
        self.pickup_btn = QtWidgets.QPushButton("Pickup")
        self.dropoff_btn = QtWidgets.QPushButton("Dropoff")
        self.susceptibility_btn = QtWidgets.QPushButton("Susc. Meter")

        self.pickup_raw_spin = QtWidgets.QSpinBox()
        self.pickup_raw_spin.setRange(-2_000_000_000, 2_000_000_000)
        self.pickup_raw_spin.setGroupSeparatorShown(True)
        self.pickup_raw_spin.setFixedHeight(26)
        self.dropoff_raw_spin = QtWidgets.QSpinBox()
        self.dropoff_raw_spin.setRange(-2_000_000_000, 2_000_000_000)
        self.dropoff_raw_spin.setGroupSeparatorShown(True)
        self.dropoff_raw_spin.setFixedHeight(26)
        self.susceptibility_raw_spin = QtWidgets.QSpinBox()
        self.susceptibility_raw_spin.setRange(-2_000_000_000, 2_000_000_000)
        self.susceptibility_raw_spin.setGroupSeparatorShown(True)
        self.susceptibility_raw_spin.setFixedHeight(26)

        self.jog_up_btn = QtWidgets.QPushButton("▲ Jog Up")
        self.jog_down_btn = QtWidgets.QPushButton("▼ Jog Down")

        for button in (
            self.move_target_btn,
            self.move_meas_btn,
            self.jog_up_btn,
            self.jog_down_btn,
            self.pickup_btn,
            self.dropoff_btn,
            self.susceptibility_btn,
        ):
            button.setFixedHeight(26)
        self.home_top_btn.setFixedHeight(27)
        self.recover_stop_btn.setFixedHeight(28)

        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(0, 2, 0, 0)
        body.setSpacing(4)

        params_hdr = QtWidgets.QLabel("MOTION PARAMETERS")
        params_hdr.setObjectName("sectionEyebrow")
        body.addWidget(params_hdr)

        for hint_lbl in (self.z_velocity_estimate, self.jog_step_estimate, self.target_raw_hint):
            hint_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Minimum)
        self.z_velocity_estimate.setMinimumHeight(40)
        self.target_raw_hint.setMinimumHeight(40)

        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.addWidget(QtWidgets.QLabel("Z velocity"), 0, 0)
        grid.addWidget(self.z_velocity_spin, 0, 1)
        grid.addWidget(self.z_velocity_estimate, 1, 0, 1, 2)
        grid.addWidget(QtWidgets.QLabel("Jog step"), 2, 0)
        grid.addWidget(self.jog_step_spin, 2, 1)
        grid.addWidget(self.jog_step_estimate, 3, 0, 1, 2)
        grid.addWidget(QtWidgets.QLabel("Raw target"), 4, 0)
        grid.addWidget(self.target_raw_spin, 4, 1)
        grid.addWidget(self.target_raw_hint, 5, 0, 1, 2)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)

        divider_move = QtWidgets.QFrame()
        divider_move.setObjectName("divider")
        body.addWidget(divider_move)

        actions_hdr = QtWidgets.QLabel("MOVE & JOG")
        actions_hdr.setObjectName("sectionEyebrow")
        body.addWidget(actions_hdr)

        action_grid = QtWidgets.QGridLayout()
        action_grid.setContentsMargins(0, 0, 0, 0)
        action_grid.setHorizontalSpacing(6)
        action_grid.setVerticalSpacing(5)
        action_grid.addWidget(self.move_target_btn, 0, 0)
        action_grid.addWidget(self.move_meas_btn, 0, 1)
        action_grid.addWidget(self.jog_up_btn, 1, 0)
        action_grid.addWidget(self.jog_down_btn, 1, 1)
        action_grid.addWidget(self.home_top_btn, 2, 0, 1, 2)
        action_grid.setColumnStretch(0, 2)
        action_grid.setColumnStretch(1, 3)
        body.addLayout(action_grid)

        body.addStretch(1)

        divider_rec = QtWidgets.QFrame()
        divider_rec.setObjectName("divider")
        body.addWidget(divider_rec)

        rec_hdr = QtWidgets.QLabel("SAFETY RECOVERY")
        rec_hdr.setObjectName("sectionEyebrow")
        body.addWidget(rec_hdr)
        body.addWidget(self.recover_stop_btn)

        motion_body = self._layout_widget(body)
        motion_body.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Expanding)
        layout.addRow(motion_body)
        parent.addWidget(card, 1)

        self.z_velocity_spin.valueChanged.connect(self._on_velocity_changed)
        self.jog_step_spin.valueChanged.connect(self._update_motion_hints)
        self.target_raw_spin.valueChanged.connect(self._update_motion_hints)
        self.move_target_btn.clicked.connect(self._move_to_target_raw)
        self.move_meas_btn.clicked.connect(self._move_to_assumed_measurement)
        self.home_top_btn.clicked.connect(self._home_to_top)
        self.jog_up_btn.clicked.connect(lambda: self._jog_relative(upward=True))
        self.jog_down_btn.clicked.connect(lambda: self._jog_relative(upward=False))

    def _build_scan_card(self, parent: QtWidgets.QVBoxLayout) -> None:
        card, layout = self._build_card(
            "Measurement Z Optimization",
            "Scan SQUID moment around MeasPos and fit peak Z.",
            compact_subtitle=True,
        )
        self.sample_height_spin = QtWidgets.QDoubleSpinBox()
        self.sample_height_spin.setRange(0.1, 20.0)
        self.sample_height_spin.setDecimals(3)
        self.sample_height_spin.setSingleStep(0.1)
        self.sample_height_spin.setSuffix(" cm")

        self.scan_half_range_spin = QtWidgets.QDoubleSpinBox()
        self.scan_half_range_spin.setRange(0.1, 10.0)
        self.scan_half_range_spin.setDecimals(2)
        self.scan_half_range_spin.setSingleStep(0.1)
        self.scan_half_range_spin.setSuffix(" cm")

        self.scan_step_spin = QtWidgets.QDoubleSpinBox()
        self.scan_step_spin.setRange(0.01, 1.0)
        self.scan_step_spin.setDecimals(3)
        self.scan_step_spin.setSingleStep(0.05)
        self.scan_step_spin.setSuffix(" cm")

        self.scan_settle_spin = QtWidgets.QDoubleSpinBox()
        self.scan_settle_spin.setRange(0.1, 10.0)
        self.scan_settle_spin.setDecimals(2)
        self.scan_settle_spin.setSingleStep(0.1)
        self.scan_settle_spin.setSuffix(" s")

        self.scan_window_hint = QtWidgets.QLabel()
        self.scan_window_hint.setObjectName("tableHint")
        self.scan_window_hint.setWordWrap(True)

        self.take_baseline_btn = QtWidgets.QPushButton("Take Baseline")
        self.take_baseline_btn.setObjectName("secondaryTint")
        self.baseline_label = QtWidgets.QLabel("Baseline not captured")
        self.baseline_label.setObjectName("tableHint")
        self.baseline_label.setWordWrap(True)
        self.scan_start_btn = QtWidgets.QPushButton("Start Scan")
        self.scan_start_btn.setObjectName("accent")
        self.scan_stop_btn = QtWidgets.QPushButton("Stop Scan")
        self.scan_stop_btn.setObjectName("danger")
        self.scan_stop_btn.setEnabled(False)
        self.scan_result_label = QtWidgets.QLabel("No scan result yet.")
        self.scan_result_label.setObjectName("tableHint")
        self.scan_result_label.setWordWrap(True)

        for widget in (
            self.sample_height_spin,
            self.scan_half_range_spin,
            self.scan_step_spin,
            self.scan_settle_spin,
        ):
            widget.setFixedHeight(26)
        for widget in (
            self.take_baseline_btn,
            self.scan_start_btn,
            self.scan_stop_btn,
        ):
            widget.setFixedHeight(30)

        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(0, 4, 0, 0)
        body.setSpacing(6)

        window_hdr = QtWidgets.QLabel("SCAN WINDOW")
        window_hdr.setObjectName("sectionEyebrow")
        body.addWidget(window_hdr)

        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(6)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow("Sample height", self.sample_height_spin)
        form.addRow("Half-range", self.scan_half_range_spin)
        form.addRow("Step size", self.scan_step_spin)
        form.addRow("Settle time", self.scan_settle_spin)
        body.addLayout(form)
        body.addWidget(self.scan_window_hint)

        divider_acq = QtWidgets.QFrame()
        divider_acq.setObjectName("divider")
        body.addWidget(divider_acq)

        acq_hdr = QtWidgets.QLabel("BASELINE & ACQUISITION")
        acq_hdr.setObjectName("sectionEyebrow")
        body.addWidget(acq_hdr)
        body.addWidget(self.take_baseline_btn)
        body.addWidget(self.baseline_label)

        body.addWidget(self.scan_start_btn)
        body.addWidget(self.scan_result_label)
        body.addStretch(1)

        self.scan_start_btn.setMinimumWidth(0)
        self.scan_stop_btn.setMinimumWidth(0)
        scan_body = self._layout_widget(body)
        scan_body.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Expanding)
        layout.addRow(scan_body)
        parent.addWidget(card, 1)

        self.sample_height_spin.valueChanged.connect(self._update_assumed_target_text)
        self.sample_height_spin.valueChanged.connect(self._update_scan_window_hint)
        self.scan_half_range_spin.valueChanged.connect(self._update_scan_window_hint)
        self.scan_step_spin.valueChanged.connect(self._update_scan_window_hint)
        self.take_baseline_btn.clicked.connect(self._take_squid_baseline)
        self.scan_start_btn.clicked.connect(self._start_scan)
        self.scan_stop_btn.clicked.connect(self._stop_scan)

    def _build_live_card(self, parent: QtWidgets.QVBoxLayout) -> None:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        apply_card_shadow(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)

        title = QtWidgets.QLabel("Live State")
        title.setObjectName("consoleTitle")
        layout.addWidget(title)

        values = QtWidgets.QHBoxLayout()
        values.setSpacing(6)
        self.live_raw_label = self._make_pill("Raw --")
        self.live_cm_label = self._make_pill("Z -- cm")
        self.live_target_label = self._make_pill("Target --")
        values.addWidget(self.live_raw_label)
        values.addWidget(self.live_cm_label)
        values.addWidget(self.live_target_label)
        layout.addLayout(values)

        self.safety_label = QtWidgets.QLabel()
        self.safety_label.setObjectName("tableHint")
        self.safety_label.setWordWrap(True)
        layout.addWidget(self.safety_label)
        parent.addWidget(card)

    def _build_plot_card(self, parent: QtWidgets.QVBoxLayout) -> None:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        apply_card_shadow(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)
        title = QtWidgets.QLabel("Z Scan Plot")
        title.setObjectName("consoleTitle")
        layout.addWidget(title)
        if pg is None:
            self.scan_plot = None
            placeholder = QtWidgets.QLabel("pyqtgraph is not installed, so the scan plot is unavailable.")
            placeholder.setWordWrap(True)
            layout.addWidget(placeholder)
        else:
            self.scan_plot = pg.PlotWidget()
            self.scan_plot.setBackground((0, 0, 0, 0))
            self.scan_plot.setLabel("left", "Moment (emu)")
            self.scan_plot.setLabel("bottom", "Z position (cm)")
            self.scan_plot.showGrid(x=True, y=True, alpha=0.18)
            self.scan_curve = self.scan_plot.plot([], [], pen=pg.mkPen("#7A0219", width=3), symbol="o", symbolBrush="#FFCA3A", symbolSize=8)
            self.suggestion_line = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#31566D", width=2, style=QtCore.Qt.PenStyle.DashLine))
            self.scan_plot.addItem(self.suggestion_line)
            self.suggestion_line.hide()
            self.suggestion_label = pg.TextItem(anchor=(0, 1), color="#31566D", fill=pg.mkBrush(255, 255, 255, 228))
            self.scan_plot.addItem(self.suggestion_label)
            self.suggestion_label.hide()
            layout.addWidget(self.scan_plot, 1)
        parent.addWidget(card, 2)

    def _build_console_card(self, parent: QtWidgets.QVBoxLayout) -> None:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        apply_glass_shadow(card, blur=24, offset_y=6, alpha=24)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        title = QtWidgets.QLabel("Activity Console")
        title.setObjectName("consoleTitle")
        layout.addWidget(title)
        self.console = QtWidgets.QPlainTextEdit()
        self.console.setObjectName("console")
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(74)
        self.console.setPlaceholderText("Connection, motion, safety, and scan events appear here.")
        layout.addWidget(self.console, 1)
        parent.addWidget(card, 1)

    def _build_card(
        self,
        title_text: str,
        subtitle_text: str,
        *,
        compact_subtitle: bool = False,
    ) -> tuple[QtWidgets.QFrame, QtWidgets.QFormLayout]:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        apply_glass_shadow(card, blur=24, offset_y=6, alpha=24)
        outer = QtWidgets.QVBoxLayout(card)
        if compact_subtitle:
            outer.setContentsMargins(10, 8, 10, 8)
            outer.setSpacing(2)
        else:
            outer.setContentsMargins(12, 10, 12, 10)
            outer.setSpacing(4)
        title = QtWidgets.QLabel(title_text)
        title.setObjectName("consoleTitle")
        title.setContentsMargins(0, 0, 0, 0)
        subtitle = QtWidgets.QLabel(subtitle_text)
        subtitle.setObjectName("compactSubtitle" if compact_subtitle else "subtitle")
        subtitle.setWordWrap(True)
        subtitle.setContentsMargins(0, 0, 0, 0)
        if compact_subtitle:
            title.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)
            subtitle.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)
        outer.addWidget(title, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        outer.addWidget(subtitle, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        form.setFormAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        form.setContentsMargins(0, 2, 0, 0)
        form.setSpacing(4)
        outer.addLayout(form, 1)
        return card, form

    def _make_pill(self, text: str) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("valuePill")
        label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        label.setMinimumHeight(30)
        return label

    def _layout_widget(self, layout: QtWidgets.QLayout) -> QtWidgets.QWidget:
        widget = QtWidgets.QWidget()
        widget.setObjectName("layoutWrapper")
        widget.setLayout(layout)
        return widget

    def _apply_local_style(self) -> None:
        app = QtWidgets.QApplication.instance()
        if isinstance(app, QtWidgets.QApplication):
            apply_glassmorphism_theme(app)
        if UPDOWN_GLASS_QSS not in self.styleSheet():
            self.setStyleSheet(self.styleSheet() + UPDOWN_GLASS_QSS)

    def _configure_accessibility(self) -> None:
        accessible_labels = (
            (self.motor_port_combo, "Motor serial COM port"),
            (self.connect_motor_btn, "Connect Z-axis motor"),
            (self.disconnect_motor_btn, "Disconnect Z-axis motor"),
            (self.refresh_ports_btn, "Refresh serial COM port list"),
            (self.squid_port_combo, "SQUID magnetometer serial COM port"),
            (self.connect_squid_btn, "Connect SQUID magnetometer"),
            (self.disconnect_squid_btn, "Disconnect SQUID magnetometer"),
            (self.vacuum_port_combo, "Vacuum controller serial COM port"),
            (self.vacuum_connect_btn, "Connect vacuum controller"),
            (self.vacuum_disconnect_btn, "Disconnect vacuum controller"),
            (self.vacuum_toggle_btn, "Toggle vacuum specimen hold"),
            (self.recover_vacuum_btn, "Recover held vacuum or lift outputs"),
            (self.current_position_pill, "Live Z position readout"),
            (self.live_cm_label, "Live Z position in centimeters"),
            (self.live_raw_label, "Live Z position in raw counts"),
            (self.top_switch_pill, "Z-axis top switch status"),
            (self.meas_pos_pill, "Current MeasPos calibration value"),
            (self.live_target_label, "Active Z target raw position"),
            (self.safety_label, "Z-axis safety envelope and motion fault status"),
            (self.settings_path_edit, "Settings INI or JSON file path"),
            (self.settings_browse_btn, "Browse for settings file"),
            (self.settings_reload_btn, "Reload settings profile"),
            (self.meas_pos_spin, "Measurement position calibration in raw counts"),
            (self.apply_suggestion_btn, "Apply scan-suggested MeasPos value"),
            (self.save_settings_btn, "Save MeasPos to settings file"),
            (self.z_velocity_spin, "Z-axis raw velocity"),
            (self.jog_step_spin, "Relative jog step size in raw counts"),
            (self.target_raw_spin, "Absolute raw Z target position"),
            (self.move_target_btn, "Move Z-axis to raw target"),
            (self.move_meas_btn, "Move Z-axis to assumed measurement target"),
            (self.jog_up_btn, "Jog Z-axis upward by jog step"),
            (self.jog_down_btn, "Jog Z-axis downward by jog step"),
            (self.home_top_btn, "Home Z-axis to top switch"),
            (self.recover_stop_btn, "Recover lift by verifying stopped in place"),
            (self.sample_height_spin, "Sample height in centimeters"),
            (self.scan_half_range_spin, "Measurement Z-scan half-range in centimeters"),
            (self.scan_step_spin, "Measurement Z-scan step size in centimeters"),
            (self.scan_settle_spin, "Measurement Z-scan settle time in seconds"),
            (self.take_baseline_btn, "Capture SQUID baseline reading"),
            (self.scan_start_btn, "Start measurement Z optimization scan"),
            (self.scan_stop_btn, "Stop active measurement Z scan"),
            (self.console, "Activity log console"),
        )
        for widget, name in accessible_labels:
            widget.setAccessibleName(name)

    def _sync_operator_status(self) -> None:
        header = getattr(self, "_glass_header", None)
        if header is None:
            return
        fault_msg = getattr(self, "_motion_fault_message", "")
        scan_running = getattr(self, "_scan_worker", None) is not None
        held = self._station_outputs_held()
        vac_faulted = held and getattr(self._vacuum_session, "faulted", False)
        motor_ok = self.controller.is_connected and not self.controller._recovery_only
        squid_ok = self.squid.is_connected
        vac_ok = self.vacuum.is_connected

        if fault_msg:
            _set_semantic_chip(header.status_chip, "Motion fault — verify stopped", "error", accessible_name="Up/Down system status")
            bar_msg = f"ERROR — {fault_msg}"
        elif vac_faulted:
            _set_semantic_chip(header.status_chip, "Vacuum recovery pending", "error", accessible_name="Up/Down system status")
            bar_msg = "ERROR — Vacuum recovery pending. Use Recover Held Vacuum / Lift Outputs."
        elif scan_running:
            _set_semantic_chip(header.status_chip, "Z scan running", "active", accessible_name="Up/Down system status")
            bar_msg = "ACTIVE — Measurement Z scan in progress. Use Stop Scan to abort safely."
        elif held:
            _set_semantic_chip(header.status_chip, "Vacuum hold active", "warning", accessible_name="Up/Down system status")
            bar_msg = "WARNING — Vacuum specimen hold is active; station ownership is retained."
        elif motor_ok and squid_ok:
            _set_semantic_chip(header.status_chip, "Motor & SQUID connected", "ready", accessible_name="Up/Down system status")
            bar_msg = "READY — Motor and SQUID connected. Click bore markers to target or run Z optimization."
        elif motor_ok:
            _set_semantic_chip(header.status_chip, "Motor connected", "ready", accessible_name="Up/Down system status")
            bar_msg = "READY — Z-axis motor connected. Connect SQUID to run measurement Z optimization."
        elif squid_ok or vac_ok:
            connected = [name for name, ok in (("SQUID", squid_ok), ("Vacuum", vac_ok)) if ok]
            _set_semantic_chip(header.status_chip, f"{' & '.join(connected)} connected", "ready", accessible_name="Up/Down system status")
            bar_msg = f"READY — {' & '.join(connected)} connected. Connect Motor for Z-axis motion."
        else:
            _set_semantic_chip(header.status_chip, "Hardware disconnected", "unavailable", accessible_name="Up/Down system status")
            bar_msg = "UNAVAILABLE — Hardware disconnected. Select COM ports above to connect Motor, SQUID, or Vacuum."

        status_bar = self.statusBar()
        if status_bar is not None:
            status_bar.showMessage(bar_msg)

    def _append(self, message: str) -> None:
        scrollbar = self.console.verticalScrollBar()
        auto_follow = scrollbar.value() >= max(scrollbar.minimum(), scrollbar.maximum() - 4)
        self.console.appendPlainText(message)
        if auto_follow:
            scrollbar.setValue(scrollbar.maximum())

    def _available_ports(self) -> list[str]:
        return sorted(port.device for port in list_ports.comports())

    def _populate_port_combo(self, combo: QtWidgets.QComboBox, ports: list[str], wanted: str = "") -> None:
        current = combo.currentText().strip()
        combo.clear()
        combo.addItem("")
        combo.addItems(ports)
        target = wanted.strip() or current
        if target:
            if combo.findText(target) < 0:
                combo.addItem(target)
            combo.setCurrentText(target)
        else:
            combo.setCurrentIndex(0)

    def _refresh_ports(self) -> None:
        if not hasattr(self, "motor_port_combo"):
            return
        ports = self._available_ports()
        self._populate_port_combo(self.motor_port_combo, ports, self._settings.motor_port)
        if hasattr(self, "vacuum_port_combo"):
            self._populate_port_combo(self.vacuum_port_combo, ports, self._settings.vacuum_port)

    def _populate_squid_ports(self) -> None:
        if not hasattr(self, "squid_port_combo"):
            return
        self._populate_port_combo(self.squid_port_combo, self._available_ports(), self._settings.squid_port)

    def _autodetect_squid_port(self) -> None:
        if self._startup_pending or self._safety_busy or self._close_after_cleanup or self._scan_worker is not None:
            return
        ports = self._available_ports()
        existing = self.squid_port_combo.currentText().strip() or self._settings.squid_port.strip()
        if existing and existing in ports:
            self._populate_port_combo(self.squid_port_combo, ports, existing)
            return

        try:
            with self._safety.store.operation_lease():
                if describe_pending(APP_ID, self._safety.store).kind != 'none':
                    return
                detected = next((port for port in ports if _probe_squid_port(port)), "")
        except HardwareSafetyError:
            return
        self._populate_port_combo(self.squid_port_combo, ports, detected)
        if detected:
            self._settings.squid_port = detected

    def _set_vacuum_toggle_visual(self, enabled: bool) -> None:
        self.vacuum_toggle_btn.setText("Vacuum ON" if enabled else "Vacuum OFF")
        self.vacuum_toggle_btn.setProperty("vacuumActive", enabled)
        self.vacuum_toggle_btn.style().unpolish(self.vacuum_toggle_btn)
        self.vacuum_toggle_btn.style().polish(self.vacuum_toggle_btn)
        self.vacuum_toggle_btn.update()

    def _update_vacuum_status(self) -> None:
        if not hasattr(self, "connections_status"):
            return
        self._update_connections_status()

    def _station_outputs_held(self):
        session = getattr(self, '_vacuum_session', None)
        return session is not None and session.active

    def _recover_vacuum_station(self):
        self._recover_now()

    def _connect_vacuum(self) -> None:
        if self._scan_worker is not None:
            self._append('Release held outputs and wait for scan cleanup before changing vacuum connections.')
            return
        if not self._safety_available():
            return
        port = self.vacuum_port_combo.currentText().strip()
        if not port:
            self._append('Select the original vacuum COM port first.')
            return
        try:
            if self._station_outputs_held():
                raise HardwareSafetyError('Use Recover now to reconnect and release the held vacuum.')
            with self._safety.store.operation_lease():
                status = describe_pending(APP_ID, self._safety.store)
                if status.kind != 'none':
                    self._safety_banner.show_status(status)
                    raise HardwareSafetyError(status.message)
                self.vacuum.connect(port)
        except Exception as exc:
            self._append('Vacuum connection failed: ' + str(exc))
            return
        self._settings.vacuum_port = port
        self._safety.vacuum_off_verified = False
        self._vacuum_command_known = False
        self._append(f'Vacuum connected on {port}; no reset or output command was issued. Pressure telemetry is unavailable.')
        self._update_vacuum_status()

    def _disconnect_vacuum(self) -> None:
        if self._scan_worker is not None:
            self._append('Wait for scan cleanup before releasing vacuum and disconnecting.')
            return
        self._run_safety(self._safety.prepare_output, lambda: self._apply_vacuum_command(False, disconnect=True))

    def _toggle_vacuum(self, enabled: bool) -> None:
        self._update_vacuum_visual(self._station_outputs_held(), known=self._vacuum_command_known)
        if self._scan_worker is not None:
            self._append('Stop the scan and wait for cleanup before changing held vacuum outputs.')
            return
        self._run_safety(self._safety.prepare_output, lambda: self._apply_vacuum_command(enabled))

    def _apply_vacuum_command(self, enabled, *, disconnect=False):
        try:
            if enabled or (self.vacuum.is_connected and not self._safety.vacuum_off_verified):
                self._safety.command_vacuum(enabled)
            if disconnect:
                self.vacuum.disconnect()
        except Exception as exc:
            self._update_vacuum_visual(self._station_outputs_held(), known=self._safety.vacuum_off_verified)
            self._safety_banner.show_status(describe_pending(APP_ID, self._safety.store))
            self._append('Vacuum command failed. ' + str(exc))
            return
        known = enabled or self._safety.vacuum_off_verified
        self._update_vacuum_visual(enabled, known=known)
        if enabled:
            self._append('Vacuum hold acknowledged.')
        elif known:
            self._append('Vacuum off acknowledged.' + (' Controller disconnected.' if disconnect else ''))
        else:
            self._append('Vacuum controller is disconnected. Its outputs are unverified.')

    def _update_vacuum_visual(self, enabled, *, known):
        self._settings.vacuum_enabled = enabled
        self._vacuum_command_known = known
        with QtCore.QSignalBlocker(self.vacuum_toggle_btn):
            self.vacuum_toggle_btn.setChecked(enabled)
        self._set_vacuum_toggle_visual(enabled)
        if enabled and self._vacuum_session.faulted:
            self.vacuum_toggle_btn.setText('Vacuum recovery pending')
        self._update_vacuum_status()

    def _load_settings_into_widgets(self) -> None:
        blockers = [
            QtCore.QSignalBlocker(widget)
            for widget in (
                self.motor_port_combo,
                self.squid_port_combo,
                self.vacuum_port_combo,
                self.vacuum_toggle_btn,
                self.meas_pos_spin,
                self.pickup_raw_spin,
                self.dropoff_raw_spin,
                self.susceptibility_raw_spin,
                self.z_velocity_spin,
                self.jog_step_spin,
                self.target_raw_spin,
                self.sample_height_spin,
                self.scan_half_range_spin,
                self.scan_step_spin,
                self.scan_settle_spin,
            )
        ]
        self.motor_port_combo.setCurrentText(self._settings.motor_port)
        self.squid_port_combo.setCurrentText(self._settings.squid_port)
        self.vacuum_port_combo.setCurrentText(self._settings.vacuum_port)
        self.settings_path_edit.setText(self._settings.settings_path)
        self.meas_pos_spin.setValue(self.settings_profile.meas_pos)
        self.pickup_raw_spin.setValue(self._settings.pickup_raw)
        self.dropoff_raw_spin.setValue(self._settings.dropoff_raw)
        self.susceptibility_raw_spin.setValue(self._settings.susceptibility_meter_raw)
        self.z_velocity_spin.setValue(self._settings.z_velocity_raw)
        self.jog_step_spin.setValue(self._settings.jog_step_raw)
        self.target_raw_spin.setValue(self._settings.target_raw)
        self.sample_height_spin.setValue(self._settings.sample_height_cm)
        self.scan_half_range_spin.setValue(self._settings.scan_half_range_cm)
        self.scan_step_spin.setValue(self._settings.scan_step_cm)
        self.scan_settle_spin.setValue(self._settings.scan_settle_s)
        self.vacuum_toggle_btn.setChecked(False)
        self._settings.vacuum_enabled = False  # A saved checkbox is not output evidence.
        self._set_vacuum_toggle_visual(bool(self._settings.vacuum_enabled))
        self._update_vacuum_status()
        del blockers

    def _apply_profile_to_ui(self, reset_motion: bool = False) -> None:
        blockers = [
            QtCore.QSignalBlocker(widget)
            for widget in (
                self.meas_pos_spin,
                self.pickup_raw_spin,
                self.dropoff_raw_spin,
                self.susceptibility_raw_spin,
                self.z_velocity_spin,
                self.jog_step_spin,
                self.target_raw_spin,
            )
        ]
        if reset_motion:
            self.pickup_raw_spin.setValue(self.settings_profile.sample_bottom)
            self.dropoff_raw_spin.setValue(self.settings_profile.sample_bottom + int(self.settings_profile.sample_height_counts * 0.9))
            self.susceptibility_raw_spin.setValue(self._settings.susceptibility_meter_raw)
            self.z_velocity_spin.setValue(self._default_z_speed_raw())
            self.jog_step_spin.setValue(self._safe_jog_step())
            self.target_raw_spin.setValue(self.settings_profile.meas_pos)
        self.meas_pos_spin.setValue(self.settings_profile.meas_pos)
        del blockers
        self.meas_pos_pill.setText(f"MeasPos {self.settings_profile.meas_pos:,} raw")
        self._calibration = read_calibration_from_settings(self.settings_profile.path)
        self._pending_meas_pos_suggestion = None
        self.apply_suggestion_btn.setEnabled(False)
        self._update_motion_hints()
        self._update_assumed_target_text()
        self._update_scan_window_hint()
        self._update_safety_label(None)
        self._update_reference_positions_text()
        self._update_connections_status()
        self._refresh_profile_model(None)

    def _counts_per_cm(self) -> int:
        return self.settings_profile.updown_motor_1cm

    def _raw_to_cm(self, raw: int) -> float | None:
        counts_per_cm = self._counts_per_cm()
        if counts_per_cm == 0:
            return None
        return raw / counts_per_cm

    def _cm_to_raw(self, cm_value: float) -> int | None:
        counts_per_cm = self._counts_per_cm()
        if counts_per_cm == 0:
            return None
        return int(round(cm_value * counts_per_cm))

    def _measurement_sign(self) -> int:
        meas_pos = self.meas_pos_spin.value() if hasattr(self, "meas_pos_spin") else self.settings_profile.meas_pos
        if meas_pos > 0:
            return 1
        if meas_pos < 0:
            return -1
        counts_per_cm = self._counts_per_cm()
        if counts_per_cm > 0:
            return 1
        if counts_per_cm < 0:
            return -1
        return 1

    def _soft_downward_margin_cm(self) -> float:
        margin_cm = 3.0
        if hasattr(self, "sample_height_spin") and hasattr(self, "scan_half_range_spin"):
            margin_cm = max(
                margin_cm,
                float(self.sample_height_spin.value()) / 2.0 + float(self.scan_half_range_spin.value()) + 0.75,
            )
        return margin_cm

    def _downward_soft_limit_raw(self) -> int:
        sign = self._measurement_sign()
        margin_raw = self._cm_to_raw(self._soft_downward_margin_cm())
        if margin_raw is None:
            margin_raw = sign * max(1000, abs(self.meas_pos_spin.value()) // 25)
        else:
            margin_raw = sign * abs(int(margin_raw))
        return int(self.meas_pos_spin.value() + margin_raw)

    def _safe_raw_bounds(self) -> tuple[int, int]:
        soft_limit_raw = self._downward_soft_limit_raw()
        logical_min = min(0, soft_limit_raw)
        logical_max = max(0, soft_limit_raw)
        return logical_min, logical_max

    def _settings_snapshot_dir(self, target: Path) -> Path:
        return target.parent / ".rapidpy_history" / target.stem

    def _create_settings_snapshot(self, target: Path) -> Path | None:
        if not target.exists():
            return None
        history_dir = self._settings_snapshot_dir(target)
        history_dir.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y-%m-%d_%H-%M-%S")
        snapshot = history_dir / f"{timestamp}{target.suffix}"
        counter = 1
        while snapshot.exists():
            snapshot = history_dir / f"{timestamp}_{counter}{target.suffix}"
            counter += 1
        shutil.copy2(target, snapshot)
        return snapshot

    def _browse_settings_path(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select Settings File",
            self.settings_path_edit.text().strip() or str(_default_settings_path()),
            "Settings Files (*.ini *.json);;INI Files (*.ini);;JSON Files (*.json);;All Files (*)",
        )
        if path:
            self.settings_path_edit.setText(path)

    def _build_current_settings_config(self, source_path: Path) -> configparser.ConfigParser:
        config = _load_settings_config(source_path) if source_path.exists() else _new_settings_config()
        if not config.has_section("SteppingMotor"):
            config.add_section("SteppingMotor")
        config["SteppingMotor"]["MeasPos"] = str(self.meas_pos_spin.value())
        return config

    def _reload_settings_profile(self) -> None:
        if self._scan_worker is not None or self.controller.operation_active:
            self._append('Wait for scan cleanup before reloading motor settings.')
            return
        if not self._safety_available():
            return
        if self._station_outputs_held():
            self._append('Release the held vacuum station before changing motor settings.')
            return
        path = Path(self.settings_path_edit.text().strip() or _default_settings_path())
        if _is_bundle_settings_path(path):
            self._append('Select station settings from a permanent folder.')
            return
        if not path.exists():
            QtWidgets.QMessageBox.warning(self, "Missing Settings", f"Could not find settings file:\n{path}")
            return
        try:
            profile = _load_settings_profile(path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Load Failed", str(exc))
            return
        self.settings_profile = profile
        self.controller.apply_settings_profile(profile)
        self._settings.settings_path = str(path)
        self._append(f"Loaded settings from {path}")
        self._apply_profile_to_ui(reset_motion=True)

    def _save_settings_file(self) -> None:
        if self._scan_worker is not None or self.controller.operation_active:
            self._append('Wait for scan cleanup before saving motor settings.')
            return
        if not self._safety_available():
            return
        if self._station_outputs_held():
            self._append('Release the held vacuum station before saving motor settings.')
            return
        path = Path(self.settings_path_edit.text().strip() or _default_settings_path())
        if _is_bundle_settings_path(path):
            self._append('Save the station settings in a permanent folder.')
            return
        if not path.suffix:
            path = path.with_suffix(".ini")
            self.settings_path_edit.setText(str(path))
        source_path = path if path.exists() else self.settings_profile.path
        try:
            config = self._build_current_settings_config(source_path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Save Failed", str(exc))
            return
        snapshot = self._create_settings_snapshot(path)
        try:
            if path.suffix.lower() == ".json":
                path.write_text(json.dumps(_settings_json_payload_from_config(config), indent=2), encoding="utf-8")
            else:
                with path.open("w", encoding="utf-8", newline="\n") as handle:
                    config.write(handle)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "Save Failed", str(exc))
            return
        self.settings_profile = _load_settings_profile(path)
        self.controller.apply_settings_profile(self.settings_profile)
        self._settings.settings_path = str(path)
        self._append(f"Saved MeasPos {self.meas_pos_spin.value():,} to {path}")
        if snapshot is not None:
            self._append(f"Snapshot saved to {snapshot}")
        self._apply_profile_to_ui(reset_motion=False)

    def _connect_motor(self) -> None:
        if self._scan_worker is not None:
            self._append('Wait for scan cleanup before changing the motor connection.')
            return
        if not self._safety_available():
            return
        port = self.motor_port_combo.currentText().strip()
        if not port:
            QtWidgets.QMessageBox.warning(self, "Missing Port", "Select the motor COM port first.")
            return
        try:
            self.controller.connect(port)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Motor Connection Error", str(exc))
            return
        self._settings.motor_port = port
        self._append(f"Connected motor on {port}")
        self._update_connections_status()
        self._poll_live_state()

    def _disconnect_motor(self) -> None:
        if self._scan_worker is not None or self.controller.operation_active:
            self._append('Stop the scan and wait for verified cleanup before disconnecting the motor.')
            return
        if not self._safety_available():
            return
        if self._station_outputs_held():
            self._append('Release the held vacuum station before disconnecting its lift.')
            return
        try:
            self.controller.disconnect()
        except Exception as exc:
            self._append(f'Lift disconnect failed. {exc}')
            return
        self._append("Disconnected motor")
        self._update_connections_status()
        self._poll_live_state()

    def _connect_squid(self) -> None:
        if self._scan_worker is not None:
            self._append('Wait for scan cleanup before changing the SQUID connection.')
            return
        if not self._safety_available():
            return
        port = self.squid_port_combo.currentText().strip()
        if not port:
            QtWidgets.QMessageBox.warning(self, "Missing Port", "Select the SQUID COM port first.")
            return
        try:
            self.squid.connect(port, baudrate=int(self._settings.squid_baud))
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "SQUID Connection Error", str(exc))
            return
        self._settings.squid_port = port
        self._append(f"Connected SQUID on {port}")
        self._update_connections_status()

    def _disconnect_squid(self) -> None:
        if self._scan_worker is not None:
            self._append('Wait for scan cleanup before disconnecting the SQUID.')
            return
        if not self._safety_available():
            return
        try:
            self.squid.disconnect()
        except Exception as exc:
            self._append(f'SQUID disconnect failed. {exc}')
            return
        self._append("Disconnected SQUID")
        self._update_connections_status()

    def _velocity_raw_scale(self) -> float:
        full_rotation = abs(float(self.settings_profile.motion_defaults.turning_motor_full_rotation))
        one_rps = abs(float(self.settings_profile.motion_defaults.turning_motor_1rps))
        if full_rotation > 0 and one_rps > 0:
            return one_rps / full_rotation
        return 2000.0

    def _raw_velocity_to_position_counts_per_second(self, raw_velocity: int | float) -> float:
        return float(raw_velocity) / self._velocity_raw_scale()

    def _position_counts_per_second_to_raw_velocity(self, position_counts_per_second: float) -> int:
        return max(1, int(round(position_counts_per_second * self._velocity_raw_scale())))

    def _default_z_speed_raw(self) -> int:
        counts_per_cm = abs(self._counts_per_cm())
        if counts_per_cm <= 0:
            return self.settings_profile.motion_defaults.lift_speed_slow
        raw_velocity = self._position_counts_per_second_to_raw_velocity(counts_per_cm * DEFAULT_MANUAL_SPEED_CM_PER_SEC)
        return max(1, min(raw_velocity, int(self.settings_profile.motion_defaults.lift_speed_fast)))

    def _safe_jog_step(self) -> int:
        counts_per_cm = abs(self._counts_per_cm())
        if counts_per_cm <= 0:
            return 4000
        return max(250, min(50_000, int(round(counts_per_cm / 10.0))))

    def _estimated_speed_cm_per_second(self, raw_velocity: int) -> float | None:
        counts_per_cm = abs(self._counts_per_cm())
        if counts_per_cm <= 0:
            return None
        return self._raw_velocity_to_position_counts_per_second(raw_velocity) / counts_per_cm

    def _format_z_velocity_estimate(self, raw_velocity: int) -> str:
        speed_cm_s = self._estimated_speed_cm_per_second(raw_velocity)
        if speed_cm_s is None:
            return "Estimated Z speed is unavailable until UpDownMotor1cm is loaded from the INI."
        return f"Estimated Z actual speed: ~{speed_cm_s:.2f} cm/s from {raw_velocity:,} raw counts/s."

    def _format_jog_step_estimate(self, step_counts: int) -> str:
        cm_value = self._raw_to_cm(step_counts)
        if cm_value is None:
            return f"Jog step: {step_counts:,} raw counts. Centimeter translation appears after UpDownMotor1cm loads."
        return f"Jog step: {step_counts:,} raw counts (~{abs(cm_value):.3f} cm)."

    def _format_target_hint(self, raw_target: int) -> str:
        cm_value = self._raw_to_cm(raw_target)
        low, high = self._safe_raw_bounds()
        if cm_value is None:
            return f"Target {raw_target:,} raw counts. Safe range [{low:,}, {high:,}]."
        return f"Target {raw_target:,} raw counts (~{cm_value:+.3f} cm). Safe range [{low:,}, {high:,}]."

    def _sample_top_for_length_cm(self, length_cm: float) -> int | None:
        sample_length_raw = self._cm_to_raw(length_cm)
        if sample_length_raw is None:
            return None
        return self.meas_pos_spin.value() + sample_length_raw

    def _update_reference_positions_text(self) -> None:
        self.reference_positions_label.setText(
            " | ".join(
                (
                    f"Zero {self.settings_profile.zero_pos:,}",
                    f"Meas {self.meas_pos_spin.value():,}",
                    f"AF {self.settings_profile.af_pos:,}",
                    f"IRM {self.settings_profile.irm_pos:,}",
                    f"S coil {self.settings_profile.scoil_pos:,}",
                    f"Floor {self.settings_profile.floor_pos:,}",
                )
            )
        )

    def _move_tolerance_counts(self) -> int:
        return max(POSITION_TOLERANCE_COUNTS, abs(self._counts_per_cm()) // 10, 100)

    def _set_motion_fault(self, message: str | None) -> None:
        self._motion_fault_message = "" if message is None else message
        self.safety_label.setProperty("faultActive", bool(self._motion_fault_message))
        self.safety_label.setProperty("status", "error" if self._motion_fault_message else "neutral")
        _repolish(self.safety_label)
        self._sync_operator_status()

    def _movement_is_downward(self, start_raw: int, target_raw: int) -> bool:
        return (target_raw - start_raw) * self._measurement_sign() > 0

    def _handle_motion_result(self, start_raw: int, target_raw: int, result: MoveResult, action: str) -> bool:
        tolerance = self._move_tolerance_counts()
        if abs(result.final_position - target_raw) <= tolerance:
            self._set_motion_fault(None)
            return True
        try:
            self.controller.stop()
        except Exception:
            pass
        try:
            self.controller.halt()
        except Exception:
            pass
        if self._movement_is_downward(start_raw, target_raw):
            message = (
                "Unexpected motor resistance stopped the holder before it reached the requested lower position. "
                f"{action} requested {target_raw:,} raw but stopped at {result.final_position:,}. "
                "Drive power was turned off; check clearance before continuing."
            )
        else:
            message = (
                f"{action} did not settle at the requested position. Requested {target_raw:,}, reached {result.final_position:,}. "
                "Drive power was turned off; check the Z axis before continuing."
            )
        self._append(message)
        self._set_motion_fault(message)
        return False

    def _update_connections_status(self) -> None:
        if self.controller.is_connected:
            motor_status = 'connected for recovery only' if self.controller._recovery_only else 'connected'
        else:
            motor_status = 'disconnected'
        squid_status = "connected" if self.squid.is_connected else "disconnected"
        vacuum_status = "connected" if self.vacuum.is_connected else "disconnected"
        vacuum_state = ('commanded ON' if self.vacuum.is_enabled else 'commanded OFF') if self._vacuum_command_known else 'unverified'
        if self._station_outputs_held() and self._vacuum_session.faulted:
            vacuum_state = 'recovery pending'
        self.connections_status.setText(
            f"Motor {motor_status} · SQUID {squid_status} · Vacuum {vacuum_status} ({vacuum_state}). Top switch: bit 4."
        )
        level = "error" if (self._station_outputs_held() and self._vacuum_session.faulted) else (
            "warning" if self._station_outputs_held() else (
                "ready" if (self.controller.is_connected or self.squid.is_connected or self.vacuum.is_connected) else "neutral"
            )
        )
        if self.connections_status.property("status") != level:
            self.connections_status.setProperty("status", level)
            _repolish(self.connections_status)
        self._sync_operator_status()

    def _profile_model(self, current_raw: int | None) -> ProfileModel:
        counts_per_cm = abs(self._counts_per_cm()) or 961
        susc_height = max(int(round(counts_per_cm * 0.80)), 4200)
        af_height = max(int(round(counts_per_cm * 1.15)), 5600)
        meas_height = max(self.settings_profile.sample_height_counts, int(round(counts_per_cm * 1.35)), 7600)
        measurement_cutoff_margin = max(int(round(counts_per_cm * 0.55)), 900)
        bands = (
            ProfileBand(
                "χ-meter coil",
                self.settings_profile.scoil_pos + susc_height,
                self.settings_profile.scoil_pos,
                18.0,
                "#6c9f7a",
                "#2d6a4f",
                value_text=f"{self.settings_profile.scoil_pos:,}",
            ),
            ProfileBand(
                "AF coil",
                self.settings_profile.af_pos + af_height,
                self.settings_profile.af_pos,
                18.0,
                "#c99864",
                "#8c5b34",
                value_text=f"{self.settings_profile.af_pos:,}",
            ),
            ProfileBand(
                "Measurement level",
                self.meas_pos_spin.value() + meas_height,
                self.meas_pos_spin.value(),
                18.0,
                "#d68d72",
                "#7a2c26",
                value_text=f"{self.meas_pos_spin.value():,}",
            ),
        )
        indicators = [
            ProfileIndicator("Top switch", 0, "left", "#7a0219", "0", bar_half_width=18.0, emphasis=True),
            ProfileIndicator(
                "1-inch sample top",
                self.settings_profile.sample_top,
                "right",
                "#8f4b45",
                f"{self.settings_profile.sample_top:,}",
                symbol="rect",
                bar_half_width=18.0,
                emphasis=True,
            ),
            ProfileIndicator(
                "Sample bottom / XY stage",
                self.settings_profile.sample_bottom,
                "left",
                "#31566d",
                f"{self.settings_profile.sample_bottom:,}",
                bar_half_width=18.0,
            ),
            ProfileIndicator(
                "Baseline",
                self.settings_profile.zero_pos,
                "right",
                "#8a6a44",
                f"{self.settings_profile.zero_pos:,}",
                bar_half_width=18.0,
            ),
        ]
        if current_raw is not None:
            indicators.append(
                ProfileIndicator("Live Z", current_raw, "right", "#31566d", f"{current_raw:,}", bar_half_width=18.0, emphasis=True)
            )
        range_bottom = self.meas_pos_spin.value() - measurement_cutoff_margin
        return ProfileModel(
            range_top=0,
            range_bottom=range_bottom,
            top_switch_raw=0,
            holder_bottom_raw=self.settings_profile.sample_bottom,
            sample_top_raw=self.settings_profile.sample_top,
            sample_bottom_raw=self.settings_profile.sample_bottom,
            zero_raw=self.settings_profile.zero_pos,
            floor_raw=self.settings_profile.floor_pos,
            live_raw=current_raw,
            bands=bands,
            indicators=tuple(indicators),
        )

    def _refresh_profile_model(self, current_raw: int | None) -> None:
        self._last_live_raw = current_raw
        model = self._profile_model(current_raw)
        self.profile_scene.set_profile(model)
        center_cm = self._raw_to_cm(self.meas_pos_spin.value())
        self.profile_scene.set_scan_detail(
            self._scan_points,
            0.0 if center_cm is None else center_cm,
            float(self.scan_half_range_spin.value()),
            self._plot_suggested_z_cm,
            self._plot_suggested_target_raw,
        )
        counts_per_cm = self._counts_per_cm()
        caption = (
            f"Reference is holder bottom / XY stage at {self.settings_profile.sample_bottom:,} raw. "
            f"Top switch is motor 0 above the bore; stage bands mark S coil {self.settings_profile.scoil_pos:,}, "
            f"AF {self.settings_profile.af_pos:,}, and measurement zone {self.meas_pos_spin.value():,}. The profile is cropped just below the measurement region."
        )
        if counts_per_cm:
            caption += f" UpDownMotor1cm = {counts_per_cm:,} counts/cm."
        self.profile_caption.setText(caption)

    def _confirm_speed_if_needed(self, raw_velocity: int) -> bool:
        if self._suppress_speed_confirm:
            self._last_confirmed_speed = raw_velocity
            return True
        estimate = self._estimated_speed_cm_per_second(raw_velocity)
        if estimate is None or estimate < HIGH_SPEED_CONFIRM_CM_PER_SEC:
            self._last_confirmed_speed = raw_velocity
            return True
        previous = self._last_confirmed_speed or self._default_z_speed_raw()
        response = QtWidgets.QMessageBox.question(
            self,
            "High Speed Confirmation",
            f"{raw_velocity:,} counts/s is about {estimate:.2f} cm/s, which is unusually fast for manual Z motion. Continue?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if response == QtWidgets.QMessageBox.StandardButton.Yes:
            self._last_confirmed_speed = raw_velocity
            return True
        self._suppress_speed_confirm = True
        self.z_velocity_spin.setValue(previous)
        self._suppress_speed_confirm = False
        return False

    def _update_motion_hints(self) -> None:
        self.z_velocity_estimate.setText(self._format_z_velocity_estimate(int(self.z_velocity_spin.value())))
        self.jog_step_estimate.setText(self._format_jog_step_estimate(int(self.jog_step_spin.value())))
        self.target_raw_hint.setText(self._format_target_hint(int(self.target_raw_spin.value())))
        self.live_target_label.setText(f"Target {self.target_raw_spin.value():,} raw")
        self._settings.z_velocity_raw = int(self.z_velocity_spin.value())
        self._settings.jog_step_raw = int(self.jog_step_spin.value())
        self._settings.target_raw = int(self.target_raw_spin.value())

    @QtCore.Slot(str, int)
    def _profile_target_selected(self, label: str, raw_position: int) -> None:
        self.target_raw_spin.setValue(int(raw_position))
        self._append(f"Selected profile target {label}: {raw_position:,} raw.")

    @QtCore.Slot(str, int)
    def _profile_target_activated(self, label: str, raw_position: int) -> None:
        self._profile_target_selected(label, raw_position)
        self._move_checked(int(raw_position), f"Move To {label}")

    def _on_velocity_changed(self, value: int) -> None:
        if self._confirm_speed_if_needed(int(value)):
            self._update_motion_hints()

    def _assumed_measurement_target_raw(self) -> int | None:
        counts_per_cm = self._counts_per_cm()
        if counts_per_cm == 0:
            return None
        return self.meas_pos_spin.value() + int(round(self.sample_height_spin.value() * counts_per_cm / 2.0))

    def _update_assumed_target_text(self) -> None:
        target = self._assumed_measurement_target_raw()
        if target is None:
            self.assumed_target_label.setText(
                "Assumed measurement target is unavailable until UpDownMotor1cm is loaded from the settings INI."
            )
            self._refresh_profile_model(self._last_live_raw)
            return
        target_cm = self._raw_to_cm(target)
        self.assumed_target_label.setText(
            f"Assumed holder target for MeasPos {self.meas_pos_spin.value():,}: {target:,} raw"
            + ("" if target_cm is None else f" (~{target_cm:+.3f} cm).")
        )
        self.meas_pos_pill.setText(f"MeasPos {self.meas_pos_spin.value():,} raw")
        self._update_reference_positions_text()
        self._refresh_profile_model(self._last_live_raw)

    def _update_scan_window_hint(self) -> None:
        center = self._assumed_measurement_target_raw()
        counts_per_cm = self._counts_per_cm()
        if center is None or counts_per_cm == 0:
            self.scan_window_hint.setText(
                "Scan window preview becomes available once UpDownMotor1cm is loaded from the INI."
            )
            return
        half_range_counts = int(round(self.scan_half_range_spin.value() * counts_per_cm))
        step_counts = max(1, int(round(self.scan_step_spin.value() * counts_per_cm)))
        start = center - half_range_counts
        end = center + half_range_counts
        low, high = self._safe_raw_bounds()
        self.scan_window_hint.setText(
            f"Assumed center {center:,}. Scan {start:,} to {end:,} in steps of {abs(step_counts):,} raw. "
            f"Safe range [{low:,}, {high:,}]."
        )
        self._settings.sample_height_cm = float(self.sample_height_spin.value())
        self._settings.scan_half_range_cm = float(self.scan_half_range_spin.value())
        self._settings.scan_step_cm = float(self.scan_step_spin.value())
        self._settings.scan_settle_s = float(self.scan_settle_spin.value())

    def _update_safety_label(self, current_raw: int | None) -> None:
        if self._motion_fault_message:
            message = self._motion_fault_message
            if current_raw is not None:
                message += f" Live Z {current_raw:,}."
            self.safety_label.setText(message)
            return
        soft_limit_raw = self._downward_soft_limit_raw()
        margin_cm = self._soft_downward_margin_cm()
        message = (
            f"Safe envelope: top switch / zero at 0, software lower clip at {soft_limit_raw:,} raw "
            f"(~{margin_cm:.2f} cm below MeasPos). Downward travel also halts on unexpected motor resistance."
        )
        if current_raw is not None:
            message += f" Live Z {current_raw:,}."
        self.safety_label.setText(message)

    def _poll_live_state(self) -> None:
        if self._startup_pending or self._safety_busy or self._close_after_cleanup or self._scan_worker is not None:
            return
        if not self.controller.is_connected or self.controller._recovery_only:
            self.current_position_pill.setText('Z recovery only' if self.controller.is_connected else 'Z disconnected')
            if self.current_position_pill.property("status") != "neutral":
                self.current_position_pill.setProperty("status", "neutral")
                _repolish(self.current_position_pill)
            _set_semantic_chip(
                self.top_switch_pill,
                "Z TOP --",
                "unavailable",
                accessible_name="Z-axis top switch status",
            )
            self.live_raw_label.setText("Raw --")
            self.live_cm_label.setText("Z -- cm")
            self._update_safety_label(None)
            self._update_connections_status()
            self._refresh_profile_model(None)
            return
        try:
            current_raw = self.controller.read_position()
            top_switch = self.controller.top_switch_active()
        except Exception as exc:
            self.current_position_pill.setText("Z read error")
            if self.current_position_pill.property("status") != "error":
                self.current_position_pill.setProperty("status", "error")
                _repolish(self.current_position_pill)
            _set_semantic_chip(
                self.top_switch_pill,
                "Z TOP ?",
                "error",
                accessible_name="Z-axis top switch status",
            )
            self._append(f"Live poll error: {exc}")
            return
        current_cm = self._raw_to_cm(current_raw)
        self._last_live_raw = current_raw
        self.current_position_pill.setText(f"Z {current_raw:,}")
        if self.current_position_pill.property("status") != "ready":
            self.current_position_pill.setProperty("status", "ready")
            _repolish(self.current_position_pill)
        _set_semantic_chip(
            self.top_switch_pill,
            "Z TOP ON" if top_switch else "Z TOP OFF",
            "warning" if top_switch else "ready",
            accessible_name="Z-axis top switch status",
        )
        self.live_raw_label.setText(f"Raw {current_raw:,}")
        self.live_cm_label.setText("Z -- cm" if current_cm is None else f"Z {current_cm:+.3f} cm")
        self._update_safety_label(current_raw)
        self._update_connections_status()
        self._refresh_profile_model(current_raw)

    def _require_motor(self) -> bool:
        if self._scan_worker is not None:
            self._append('Wait for the active scan to settle before starting another lift operation.')
            return False
        if self.controller.is_connected:
            if self.controller._recovery_only:
                self._append('Select Connect for the lift before moving it.')
                return False
            return True
        QtWidgets.QMessageBox.warning(self, "Motor Not Connected", "Connect the up/down motor first.")
        return False

    @_prepare_lift_output
    def _move_checked(self, target: int, action: str, *, allow_outside_safe_bounds: bool = False) -> MoveResult | None:
        if not self._require_motor():
            return None
        velocity = int(self.z_velocity_spin.value())
        if not self._confirm_speed_if_needed(velocity):
            return None
        try:
            start_raw = self.controller.read_position()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, f"{action} Error", str(exc))
            return None
        if not allow_outside_safe_bounds:
            low, high = self._safe_raw_bounds()
            if not (low <= target <= high):
                QtWidgets.QMessageBox.warning(
                    self,
                    "Target Outside Safe Bounds",
                    f"{action} target {target:,} is outside the enforced safe range [{low:,}, {high:,}].",
                )
                return None
        try:
            result = self.controller.move_to_raw(target, velocity)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, f"{action} Error", str(exc))
            return None
        self._append(f"{action}: target={target:,}, final={result.final_position:,}, success={result.success}")
        if not self._handle_motion_result(start_raw, target, result, action):
            self._poll_live_state()
            QtWidgets.QMessageBox.warning(self, "Motion Safety Stop", self._motion_fault_message)
            return None
        self._poll_live_state()
        return result

    def _move_to_target_raw(self) -> None:
        self._move_checked(int(self.target_raw_spin.value()), "Move To Raw Target")

    def _move_to_assumed_measurement(self) -> None:
        target = self._assumed_measurement_target_raw()
        if target is None:
            QtWidgets.QMessageBox.warning(self, "Missing UpDownMotor1cm", "Load a settings INI with UpDownMotor1cm first.")
            return
        self._move_checked(target, "Move To Assumed Meas Z")

    @_prepare_lift_output
    def _home_to_top(self) -> None:
        if not self._require_motor():
            return
        try:
            result = self.controller.home_to_top()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Home To Top Error", str(exc))
            return
        self._set_motion_fault(None)
        self._append(f"Home To Top: final={result.final_position:,}, success={result.success}")
        self._poll_live_state()

    @_prepare_lift_output
    def _move_to_preset(self, name: str, target: int, use_pickup: bool = False, use_dropoff: bool = False) -> None:
        if not self._require_motor():
            return
        try:
            if use_pickup:
                result = self.controller.sample_pickup()
            elif use_dropoff:
                result = self.controller.sample_dropoff()
            else:
                velocity = int(self.z_velocity_spin.value())
                if not self._confirm_speed_if_needed(velocity):
                    return
                result = self.controller.move_to_raw(target, velocity)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, f"{name.title()} Error", str(exc))
            return
        self._append(f"{name.title()}: target={target:,}, final={result.final_position:,}, success={result.success}")
        self._poll_live_state()

    @_prepare_lift_output
    def _jog_relative(self, upward: bool) -> None:
        if not self._require_motor():
            return
        velocity = int(self.z_velocity_spin.value())
        if not self._confirm_speed_if_needed(velocity):
            return
        step = abs(int(self.jog_step_spin.value()))
        sign = self._measurement_sign()
        delta = -step * sign if upward else step * sign
        current = self.controller.read_position()
        target = current + delta
        low, high = self._safe_raw_bounds()
        if not (low <= target <= high):
            QtWidgets.QMessageBox.warning(
                self,
                "Jog Outside Safe Bounds",
                f"Requested jog would move to {target:,}, outside [{low:,}, {high:,}].",
            )
            return
        try:
            result = self.controller.jog_relative(delta, velocity)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Jog Error", str(exc))
            return
        direction = "Jog Up" if upward else "Jog Down"
        self._append(f"{direction}: delta={delta:,}, final={result.final_position:,}, success={result.success}")
        if not self._handle_motion_result(current, target, result, direction):
            self._poll_live_state()
            QtWidgets.QMessageBox.warning(self, "Motion Safety Stop", self._motion_fault_message)
            return
        self._poll_live_state()

    def _take_squid_baseline(self) -> None:
        if self._scan_worker is not None:
            self._append('Wait for scan cleanup before replacing the SQUID baseline.')
            return
        if not self._safety_available():
            return
        if not self.squid.is_connected:
            QtWidgets.QMessageBox.warning(self, "SQUID Not Connected", "Connect the SQUID port first.")
            return
        self.take_baseline_btn.setEnabled(False)
        QtWidgets.QApplication.processEvents()
        try:
            self._baseline_raw = self.squid.take_baseline()
        except Exception as exc:
            self.take_baseline_btn.setEnabled(True)
            QtWidgets.QMessageBox.warning(self, "Baseline Error", str(exc))
            return
        self.take_baseline_btn.setEnabled(True)
        x_raw, y_raw, z_raw = self._baseline_raw
        x_emu = x_raw * self._calibration.xcal * self._calibration.range_fact
        y_emu = y_raw * self._calibration.ycal * self._calibration.range_fact
        z_emu = z_raw * self._calibration.zcal * self._calibration.range_fact
        self.baseline_label.setText(
            f"Baseline captured: X {x_emu:+.3e}, Y {y_emu:+.3e}, Z {z_emu:+.3e} emu"
        )
        self._append("Captured SQUID baseline for measurement-position scan.")

    def _scan_targets(self) -> tuple[list[int], int, int] | None:
        center = self._assumed_measurement_target_raw()
        counts_per_cm = self._counts_per_cm()
        if center is None or counts_per_cm == 0:
            QtWidgets.QMessageBox.warning(self, "Missing UpDownMotor1cm", "Load a settings INI with UpDownMotor1cm first.")
            return None
        half_range_counts = int(round(self.scan_half_range_spin.value() * counts_per_cm))
        step_counts = int(round(self.scan_step_spin.value() * counts_per_cm))
        if step_counts == 0:
            QtWidgets.QMessageBox.warning(self, "Invalid Step", "Scan step is too small after conversion to raw counts.")
            return None
        low, high = self._safe_raw_bounds()
        requested_start = center - half_range_counts
        requested_stop = center + half_range_counts
        lower = max(min(requested_start, requested_stop), low)
        upper = min(max(requested_start, requested_stop), high)
        if lower > upper:
            QtWidgets.QMessageBox.warning(self, "Unsafe Scan Window", "The requested scan window falls completely outside the enforced safe range.")
            return None
        step_abs = abs(step_counts)
        values: list[int] = []
        current = lower
        while current <= upper:
            values.append(current)
            current += step_abs
        if values[-1] != upper:
            values.append(upper)
        return values, low, high

    @_prepare_lift_output
    def _start_scan(self) -> None:
        if self._scan_worker is not None:
            return
        if not self._require_motor():
            return
        if not self.squid.is_connected:
            QtWidgets.QMessageBox.warning(self, "SQUID Not Connected", "Connect the SQUID port before starting the scan.")
            return
        if self._baseline_raw is None:
            QtWidgets.QMessageBox.warning(self, "Baseline Required", "Take a SQUID baseline before starting the scan.")
            return
        target_info = self._scan_targets()
        if target_info is None:
            return
        targets, safe_min_raw, safe_max_raw = target_info
        assumed_target = self._assumed_measurement_target_raw()
        if assumed_target is None:
            return
        self._scan_points = []
        self._refresh_plot()
        self.scan_start_btn.setEnabled(False)
        self.scan_stop_btn.setEnabled(True)
        self.apply_suggestion_btn.setEnabled(False)
        scan_start = targets[0]
        scan_stop = targets[-1]
        self.scan_result_label.setText(
            f"Running scan from {scan_start:,} to {scan_stop:,} raw with {len(targets)} points."
        )
        worker = ScanWorker(
            controller=self.controller,
            squid=self.squid,
            calibration=self._calibration,
            baseline_raw=self._baseline_raw,
            target_positions=targets,
            settle_s=float(self.scan_settle_spin.value()),
            velocity_raw=int(self.z_velocity_spin.value()),
            sample_height_cm=float(self.sample_height_spin.value()),
            counts_per_cm=self._counts_per_cm(),
            target_meas_center_raw=assumed_target,
            safe_min_raw=safe_min_raw,
            safe_max_raw=safe_max_raw,
            parent=self,
        )
        worker.point_acquired.connect(self._handle_scan_point)
        worker.scan_complete.connect(self._handle_scan_complete)
        worker.scan_failed.connect(self._handle_scan_failed)
        worker.log_message.connect(self._append)
        worker.finished.connect(self._scan_thread_finished)
        self._scan_worker = worker
        self._sync_operator_status()
        self._append(
            f"Starting measurement Z scan with {len(targets)} points around assumed target {assumed_target:,}; "
            f"sample height {self.sample_height_spin.value():.3f} cm, step {self.scan_step_spin.value():.3f} cm, settle {self.scan_settle_spin.value():.2f} s."
        )
        worker.start()

    def _stop_scan(self) -> None:
        if self._scan_worker is None:
            return
        self._scan_worker.request_stop()
        self._append("Requested scan stop.")

    @QtCore.Slot(object)
    def _handle_scan_point(self, point: ScanPoint) -> None:
        self._scan_points.append(point)
        self._refresh_plot()

    @QtCore.Slot(object)
    def _handle_scan_complete(self, result: ScanResult) -> None:
        self._scan_points = list(result.points)
        self._refresh_plot(result.suggested_z_cm, result.suggested_target_raw)
        if result.suggested_meas_pos_raw is not None:
            self._pending_meas_pos_suggestion = result.suggested_meas_pos_raw
            self.apply_suggestion_btn.setEnabled(True)
        else:
            self._pending_meas_pos_suggestion = None
            self.apply_suggestion_btn.setEnabled(False)
        summary = "No suggestion available."
        if result.suggested_z_cm is not None and result.suggested_meas_pos_raw is not None and result.suggested_target_raw is not None:
            measurement_cm = self._raw_to_cm(result.suggested_target_raw)
            summary = (
                f"Best fit ({result.fit_method}) gives optimal holder target {result.suggested_target_raw:,} raw"
                + ("" if measurement_cm is None else f" ({measurement_cm:+.3f} cm)")
                + f", mapping to MeasPos {result.suggested_meas_pos_raw:,} raw and Z {result.suggested_z_cm:+.3f} cm."
            )
        if result.note:
            summary = summary + " " + result.note
        self.scan_result_label.setText(summary)
        self._append(summary)

    @QtCore.Slot(str)
    def _handle_scan_failed(self, message: str) -> None:
        if "did not settle" in message or "protect the holder" in message:
            self._set_motion_fault(message)
        self.scan_result_label.setText(message)
        self._append(f"Scan failed: {message}")
        if not self._close_after_cleanup:
            QtWidgets.QMessageBox.warning(self, "Scan Failed", message)

    @QtCore.Slot()
    def _scan_thread_finished(self) -> None:
        self.scan_start_btn.setEnabled(True)
        self.scan_stop_btn.setEnabled(False)
        self._scan_worker = None
        self._sync_operator_status()
        self._poll_live_state()
        if self._close_after_cleanup:
            QtCore.QTimer.singleShot(0, self.close)

    def _recover_lift_stop(self) -> None:
        if self._scan_worker is not None:
            self._append('Stop the scan and wait for cleanup before explicit lift recovery.')
            return
        self._run_safety(self._safety.verify_lift, lambda: self._set_motion_fault(None))

    def _refresh_plot(self, suggested_z_cm: float | None = None, suggested_target_raw: int | None = None) -> None:
        self._plot_suggested_z_cm = suggested_z_cm
        self._plot_suggested_target_raw = suggested_target_raw
        center_cm = self._raw_to_cm(self.meas_pos_spin.value())
        self.profile_scene.set_scan_detail(
            self._scan_points,
            0.0 if center_cm is None else center_cm,
            float(self.scan_half_range_spin.value()),
            suggested_z_cm,
            suggested_target_raw,
        )

    def _apply_scan_suggestion(self) -> None:
        suggested = getattr(self, "_pending_meas_pos_suggestion", None)
        if suggested is None:
            return
        self.meas_pos_spin.setValue(int(suggested))
        self._append(f"Accepted suggested MeasPos {suggested:,}. Save the settings file when ready.")
        self._update_assumed_target_text()
        self.apply_suggestion_btn.setEnabled(False)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if self._scan_worker is not None and self._scan_worker.isRunning():
            if not self._close_after_cleanup:
                self._close_after_cleanup = True
                self._scan_worker.request_stop()
                self._append('Stopping the scan and checking that the lift has stopped.')
            event.ignore()
            return
        self._close_after_cleanup = True
        self._close_guard.handle_close(event)
        if not event.isAccepted():
            return
        try:
            self._settings = UpDownSettings(
                motor_port=self.motor_port_combo.currentText().strip(),
                squid_port=self.squid_port_combo.currentText().strip(),
                vacuum_port=self.vacuum_port_combo.currentText().strip(),
                squid_baud=self._settings.squid_baud,
                settings_path=self.settings_path_edit.text().strip(),
                min_raw_count=self._safe_raw_bounds()[0],
                max_raw_count=self._safe_raw_bounds()[1],
                pickup_raw=int(self.pickup_raw_spin.value()),
                dropoff_raw=int(self.dropoff_raw_spin.value()),
                susceptibility_meter_raw=int(self.susceptibility_raw_spin.value()),
                z_velocity_raw=int(self.z_velocity_spin.value()),
                jog_step_raw=int(self.jog_step_spin.value()),
                target_raw=int(self.target_raw_spin.value()),
                sample_height_cm=float(self.sample_height_spin.value()),
                scan_half_range_cm=float(self.scan_half_range_spin.value()),
                scan_step_cm=float(self.scan_step_spin.value()),
                scan_settle_s=float(self.scan_settle_spin.value()),
                vacuum_enabled=self._station_outputs_held(),
            )
            save_settings(self._settings)
        except Exception as exc:
            self._append(f'Could not save Up/Down settings. {exc}')
        super().closeEvent(event)


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    assets_dir = asset_directory(
        "updown_control_assets",
        Path(__file__).resolve().parent.parent / "assets",
    )
    set_app_icon(app, "updown_control_icon.png", assets_dir)
    window = MainWindow()
    set_app_icon(window, "updown_control_icon.png", assets_dir)
    window.show()
    return app.exec()
