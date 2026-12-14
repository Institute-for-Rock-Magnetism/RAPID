"""RapidPy changer XY control application.

This module keeps the VB6 operator-facing raw motor velocity inputs while also
showing physically meaningful speed estimates.

Important velocity clarification:
- VB6 changer move commands use controller raw velocity units, not direct stage
    position counts per second.
- The raw-to-position scale is derived from the loaded INI as
    TurningMotor1rps / abs(TurningMotorFullRotation).
- In Paleomag_v3.INI that is 16,000,000 / 8,000 = 2,000 raw units per
    position-count-per-second.
- A raw command of 1,000,000 therefore means about 500 position counts/s,
    not 1,000,000 position counts/s.
- The UI combines that scale with the loaded XYTable cup spacing and
    UpDownMotor1cm so operators can keep VB6-compatible raw inputs while seeing
    estimated cm/s values that match the physical stage.
"""

from __future__ import annotations

import configparser
from datetime import datetime
import json
import shutil
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Event
from uuid import uuid4

import serial
from serial.tools import list_ports
from PySide6 import QtCore, QtGui, QtWidgets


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
    fit_workspace_window,
    install_glass_shell,
)
from rapidpy_common.sample_tray import TRAY_GRID_ROWS, TRAY_ROW_STEP  # noqa: E402
from rapidpy_common.paths import station_data_directory  # noqa: E402
from rapidpy_common.safety_ui import LifecycleRunner, SafetyBanner  # noqa: E402
from rapidpy_common.startup_closeout import SafeStateResult, describe_pending  # noqa: E402
try:
    from dc_motor_control.motor_safety import (
        MotorCloseoutGuard, MotorCommandThread, MotorLifecycle, MotorSafety,
    )
except ModuleNotFoundError as exc:
    if exc.name != "dc_motor_control.motor_safety":
        raise
    from dc_motor_control.dc_motor_control.motor_safety import (
        MotorCloseoutGuard, MotorCommandThread, MotorLifecycle, MotorSafety,
    )
from rapidpy_common.ui import (  # noqa: E402
    apply_window_bounds_guard,
    set_app_icon,
)


from .profile import (
    HoleCalibration, SettingsProfile, _new_settings_config, _settings_profile_from_config,
)
from .stage_scene import StageScene, TRAY_CUP_PITCH_IN, tray_logical_bounds, tray_logical_hole_positions


CONFIG_PATH = Path.home() / ".rapidpy_changer_xy_control.json"
_SETTINGS_FILE = Path("VB6") / "settings" / "Paleomag_v3.INI"


def _stable_settings_path(path: Path) -> Path:
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle is None:
        return path
    path = path.resolve()
    in_bundle = path.is_relative_to(Path(bundle).resolve())
    if not in_bundle and not any(part.upper().startswith("_MEI") for part in path.parts):
        return path

    installed = station_data_directory("changer_xy_control") / path.name
    if in_bundle and path.is_file() and not installed.exists():
        temporary = installed.with_name(f"{installed.name}.{uuid4().hex}.tmp")
        try:
            shutil.copyfile(path, temporary)
            temporary.replace(installed)
        finally:
            temporary.unlink(missing_ok=True)
    return installed


_BUNDLE = getattr(sys, "_MEIPASS", None)
DEFAULT_SETTINGS_PATH = _stable_settings_path(
    (Path(_BUNDLE) if _BUNDLE else Path(__file__).resolve().parents[3]) / _SETTINGS_FILE
)


def _repolish(widget: QtWidgets.QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _set_widget_status(widget: QtWidgets.QWidget, level: str) -> None:
    if widget.property("status") != level:
        widget.setProperty("status", level)
        _repolish(widget)


CHANGER_GLASS_QSS = f"""
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 250, 248, 0.72));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.84), stop:1 rgba(255, 252, 250, 0.66));
    border: 1px solid rgba(255, 255, 255, 0.92);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 16px;
    margin: 0px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.93), stop:1 rgba(255, 247, 243, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-radius: 16px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#kpiTile {{
    background: rgba(255, 255, 255, 0.82);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 11px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#switchTile {{
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid rgba(122, 2, 25, 0.12);
    border-radius: 9px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#safetyInterlock {{
    background: rgba(255, 247, 224, 0.86);
    border: 1px solid rgba(212, 150, 24, 0.45);
    border-left: 3px solid #b87b12;
    border-radius: 10px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#safetyInterlock[status="warning"] {{
    background: rgba(255, 237, 213, 0.94);
    border: 1px solid rgba(180, 83, 9, 0.55);
    border-left: 4px solid #b45309;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QFrame#divider {{
    background: rgba(122, 2, 25, 0.12);
    min-height: 1px;
    max-height: 1px;
    border: none;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QScrollArea#panelScroll,
QMainWindow#changerWindow QWidget#glassBackdrop QScrollArea#panelScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13.5px;
    font-weight: 760;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#kpiCaption {{
    color: {GLASS.muted};
    font-size: 9px;
    font-weight: 720;
    letter-spacing: 0.5px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#kpiUnit {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 600;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#heroValue {{
    color: {GLASS.maroon_dark};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 18px;
    font-weight: 780;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#heroCupValue {{
    color: {GLASS.ink};
    font-size: 16px;
    font-weight: 780;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#switchCaption {{
    color: {GLASS.muted};
    font-size: 8.8px;
    font-weight: 740;
    letter-spacing: 0.45px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#switchValue {{
    background: rgba(255, 255, 255, 0.84);
    border: 1px solid rgba(73, 59, 62, 0.22);
    border-radius: 6px;
    padding: 2px 5px;
    color: #493b3e;
    font-size: 9.8px;
    font-weight: 720;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#switchValue[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.45);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#switchValue[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.92);
    border-color: rgba(202, 138, 4, 0.50);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#switchValue[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.50);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#switchValue[status="unavailable"] {{
    color: #6f6265;
    background: rgba(244, 238, 236, 0.85);
    border-color: rgba(122, 2, 25, 0.14);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#statusChip {{
    background: rgba(255, 255, 255, 0.80);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 9px;
    padding: 4px 9px;
    color: #493b3e;
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.45);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.92);
    border-color: rgba(202, 138, 4, 0.50);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.94);
    border-color: rgba(180, 83, 9, 0.50);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#statusChip[status="error"],
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.48);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.45);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#portStatus {{
    background: rgba(244, 238, 236, 0.86);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 7px;
    padding: 2px 6px;
    color: #5f5154;
    font-size: 10px;
    font-weight: 700;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#portStatus[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.42);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#portStatus[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.45);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#mapStatus {{
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-left: 3px solid {GLASS.maroon};
    border-radius: 10px;
    padding: 6px 10px;
    color: {GLASS.ink};
    font-size: 11px;
    font-weight: 560;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#tableHint {{
    color: #524340;
    background: rgba(255, 252, 248, 0.82);
    border: 1px solid rgba(122, 2, 25, 0.12);
    border-radius: 8px;
    padding: 4px 7px;
    font-size: 9.8px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#tableHint[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.88);
    border-color: rgba(180, 83, 9, 0.42);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#profileBadge {{
    color: #4f403b;
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 9px;
    padding: 5px 8px;
    font-size: 10.5px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLabel#legendItem {{
    color: {GLASS.muted};
    font-size: 10px;
    font-weight: 620;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton {{
    min-height: 24px;
    padding: 4px 10px;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 600;
    color: {GLASS.ink};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(250, 245, 242, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.26);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton:hover {{
    background: rgba(255, 255, 255, 1.0);
    border-color: rgba(122, 2, 25, 0.52);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: rgba(56, 46, 48, 0.44);
    background: rgba(255, 255, 255, 0.42);
    border: 1px dashed rgba(122, 2, 25, 0.20);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    font-weight: 720;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.78);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 0.65);
    background: rgba(122, 2, 25, 0.35);
    border: 1px solid rgba(122, 2, 25, 0.25);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#secondaryTint:enabled {{
    color: {GLASS.maroon_dark};
    background: rgba(253, 181, 21, 0.24);
    border: 1px solid rgba(180, 120, 10, 0.48);
    font-weight: 680;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#secondaryTint:enabled:hover {{
    background: rgba(253, 181, 21, 0.42);
    border-color: rgba(122, 2, 25, 0.48);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#compactTool {{
    min-height: 22px;
    padding: 3px 6px;
    border-radius: 8px;
    font-size: 10.3px;
    font-weight: 620;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QToolButton#helpBtn {{
    min-width: 22px;
    max-width: 22px;
    min-height: 22px;
    max-height: 22px;
    border-radius: 11px;
    background: rgba(255, 255, 255, 0.88);
    border: 1px solid rgba(122, 2, 25, 0.28);
    color: {GLASS.maroon};
    font-weight: 760;
    font-size: 11px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QToolButton#helpBtn:hover {{
    background: rgba(253, 181, 21, 0.32);
    border-color: {GLASS.maroon};
}}
QMainWindow#changerWindow QWidget#glassBackdrop QWidget#portToggleGroup {{
    background: rgba(255, 255, 255, 0.90);
    border: 1px solid rgba(122, 2, 25, 0.26);
    border-radius: 9px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#portToggle {{
    min-width: 28px;
    min-height: 18px;
    padding: 2px 5px;
    border: 1px solid transparent;
    border-radius: 6px;
    background: transparent;
    color: #5d4d49;
    font-size: 10px;
    font-weight: 660;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPushButton#portToggle:checked {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    color: #ffffff;
    border: 1px solid rgba(122, 2, 25, 0.82);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLineEdit,
QMainWindow#changerWindow QWidget#glassBackdrop QComboBox,
QMainWindow#changerWindow QWidget#glassBackdrop QSpinBox {{
    min-height: 22px;
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid rgba(122, 2, 25, 0.24);
    border-radius: 8px;
    padding: 3px 7px;
    color: {GLASS.ink};
}}
QMainWindow#changerWindow QWidget#glassBackdrop QComboBox {{
    padding-right: 26px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QSpinBox {{
    padding-right: 24px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-weight: 640;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QLineEdit:focus,
QMainWindow#changerWindow QWidget#glassBackdrop QComboBox:focus,
QMainWindow#changerWindow QWidget#glassBackdrop QSpinBox:focus {{
    border: 2px solid {GLASS.maroon};
    background: rgba(255, 255, 255, 0.98);
}}
QMainWindow#changerWindow QWidget#glassBackdrop QCheckBox#updownModeCheckBox {{
    color: #51360d;
    font-size: 11px;
    font-weight: 720;
    background: transparent;
    border: none;
    padding: 1px 0px;
    spacing: 8px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QCheckBox#updownModeCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid #9a6710;
    background: #fffdf8;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QCheckBox#updownModeCheckBox::indicator:checked {{
    background: {GLASS.maroon};
    border: 1.5px solid {GLASS.maroon_dark};
}}
QMainWindow#changerWindow QWidget#glassBackdrop QTabWidget#rightTabs::pane {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.84), stop:1 rgba(255, 252, 250, 0.68));
    border: 1px solid rgba(255, 255, 255, 0.92);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 14px;
    top: -1px;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QTabBar::tab {{
    background: rgba(255, 255, 255, 0.56);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-bottom: none;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    padding: 6px 13px;
    margin-right: 4px;
    color: {GLASS.muted};
    font-size: 11px;
    font-weight: 660;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QTabBar::tab:selected {{
    background: rgba(255, 255, 255, 0.94);
    color: {GLASS.maroon_dark};
    border-color: rgba(122, 2, 25, 0.24);
    border-bottom: 2px solid {GLASS.maroon};
}}
QMainWindow#changerWindow QWidget#glassBackdrop QTableWidget#cupTable {{
    background: rgba(255, 255, 255, 0.78);
    alternate-background-color: rgba(253, 246, 240, 0.72);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 10px;
    gridline-color: rgba(122, 2, 25, 0.09);
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    selection-background-color: rgba(253, 181, 21, 0.45);
    selection-color: {GLASS.ink};
}}
QMainWindow#changerWindow QWidget#glassBackdrop QTableWidget#cupTable QHeaderView::section {{
    background: rgba(250, 242, 238, 0.92);
    border: none;
    border-right: 1px solid rgba(122, 2, 25, 0.10);
    border-bottom: 1px solid rgba(122, 2, 25, 0.22);
    padding: 5px 6px;
    color: {GLASS.maroon_dark};
    font-family: "Segoe UI", sans-serif;
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#changerWindow QWidget#glassBackdrop QPlainTextEdit#console {{
    background: rgba(34, 24, 28, 0.90);
    color: #fff2cc;
    border: 1px solid rgba(122, 2, 25, 0.30);
    border-radius: 10px;
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10px;
    selection-background-color: {GLASS.maroon};
}}
QMainWindow#changerWindow QStatusBar {{
    background: rgba(255, 250, 247, 0.92);
    border-top: 1px solid rgba(122, 2, 25, 0.16);
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#changerWindow QStatusBar::item {{
    border: none;
}}
"""


@dataclass(slots=True)
class AppConfig:
    x_port: str = "COM4"
    y_port: str = "COM5"
    updown_port: str = "COM6"
    sensor_port: str = ""
    updown_disabled: bool = False
    settings_path: str = str(DEFAULT_SETTINGS_PATH)
    selected_hole: int = 1
    calibrations: list[HoleCalibration] = field(default_factory=list)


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


def _load_settings_profile(settings_path: Path) -> SettingsProfile:
    settings_path = _stable_settings_path(settings_path)
    return _settings_profile_from_config(settings_path, _load_settings_config(settings_path))


class SerialProbe:
    def __init__(self) -> None:
        self._serial: serial.Serial | None = None

    @property
    def is_connected(self) -> bool:
        return self._serial is not None and self._serial.is_open

    def connect(self, port: str, baudrate: int = 9600, timeout: float = 0.35) -> None:
        self.disconnect()
        self._serial = serial.Serial(
            port=port,
            baudrate=baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=timeout,
            write_timeout=timeout,
        )

    def disconnect(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None


class ChangerStageController:
    def __init__(self, profile: SettingsProfile, *, store=None) -> None:
        self.motion_defaults = profile.motion_defaults
        self.x_axis = profile.x_axis
        self.y_axis = profile.y_axis
        self.updown_axis = profile.updown_axis
        self.motors = MotorSafety("changer_xy_control", {
            "x": self.x_axis, "y": self.y_axis, "updown": self.updown_axis,
        }, store=store, client_factory=lambda: MotorSerialClient(config=self.motion_defaults))
        self._sensor_probe = SerialProbe()
        self._sensor_port = ""

    def apply_settings_profile(self, profile: SettingsProfile) -> None:
        axes = {"x": profile.x_axis, "y": profile.y_axis, "updown": profile.updown_axis}
        if any(axes[name] != self.motors.axes[name] for name in self.motors.bound):
            raise HardwareError("Disconnect the motors before changing their addresses.")
        self.motors.axes = axes
        self.motion_defaults = profile.motion_defaults
        self.x_axis = profile.x_axis
        self.y_axis = profile.y_axis
        self.updown_axis = profile.updown_axis
        for client in self.motors.clients.values():
            client.config = profile.motion_defaults

    def shutdown(self) -> None:
        self.motors.disconnect(self.motors.bound)
        self.disconnect_sensor()

    def axis_port(self, key: str) -> str:
        axis = self.motors.bound.get(key)
        return axis.port if axis is not None else ""

    def connect_axis(self, key: str, port: str) -> None:
        port = port.strip().upper()
        if not port:
            raise HardwareError("A COM port is required.")
        existing_port = self.axis_port(key)
        if existing_port and existing_port != port:
            self.disconnect_axis(key)
        self.motors.connect(port, (key,))

    def disconnect_axis(self, key: str) -> None:
        self.motors.disconnect((key,))

    def connect_sensor(self, port: str) -> None:
        port = port.strip()
        if not port:
            raise HardwareError("A COM port is required.")
        self._sensor_probe.connect(port)
        self._sensor_port = port

    def disconnect_sensor(self) -> None:
        self._sensor_probe.disconnect()
        self._sensor_port = ""

    @property
    def sensor_port(self) -> str:
        return self._sensor_port

    @property
    def sensor_connected(self) -> bool:
        return self._sensor_probe.is_connected

    def axis_connected(self, key: str) -> bool:
        client = self.motors.clients.get(self.axis_port(key))
        return bool(client is not None and client.is_connected)

    def _client_for_axis(self, key: str) -> MotorSerialClient:
        port = self.axis_port(key)
        if not port:
            raise HardwareError(f"Axis {key.upper()} is not assigned to a COM port.")
        client = self.motors.clients.get(port)
        if client is None or not client.is_connected:
            raise HardwareError(f"Axis {key.upper()} is not connected.")
        return client

    def _axis(self, key: str) -> MotorAxisConfig:
        if key == "x":
            return self.x_axis
        if key == "y":
            return self.y_axis
        return self.updown_axis

    def read_axis_position(self, key: str) -> int:
        client = self._client_for_axis(key)
        return client.read_position(self._axis(key))

    def read_xy_position(self) -> tuple[int | None, int | None]:
        x_pos = self.read_axis_position("x") if self.axis_connected("x") else None
        y_pos = self.read_axis_position("y") if self.axis_connected("y") else None
        return x_pos, y_pos

    def check_status_bit(self, key: str, bit: int) -> int:
        client = self._client_for_axis(key)
        return client.check_internal_status(self._axis(key), bit)

    def reference_switch_states(self) -> dict[str, bool | None]:
        states: dict[str, bool | None] = {
            "z_top": None,
            "x_load": None,
            "x_center": None,
            "y_load": None,
            "y_center": None,
        }
        if self.axis_connected("updown"):
            states["z_top"] = self.check_status_bit("updown", 4) == 1
        if self.axis_connected("x"):
            states["x_load"] = self.check_status_bit("x", 4) == 0
            states["x_center"] = self.check_status_bit("x", 5) == 0
        if self.axis_connected("y"):
            states["y_load"] = self.check_status_bit("y", 5) == 0
            states["y_center"] = self.check_status_bit("y", 6) == 0
        return states

    def home_to_top(self, *, cancel=None) -> MoveResult:
        self._require_axes("updown")
        return self.motors.run_motion("home_to_top", ("updown",), self._home_to_top, cancel or Event())

    def _home_to_top(self) -> MoveResult:
        client = self._client_for_axis("updown")
        return client.home_to_top(self.updown_axis)

    def _require_axes(self, *keys: str) -> None:
        missing = [key.upper() for key in keys if not self.axis_connected(key)]
        if missing:
            raise HardwareError(f"Missing motor connections: {', '.join(missing)}")

    def _prepare_xy_motion(self, action: str, *, allow_without_updown: bool = False) -> None:
        self._require_axes("x", "y")
        if not self.axis_connected("updown"):
            if allow_without_updown:
                return
            raise HardwareError(f"Cannot {action}: Z / up-down axis is not connected.")
        if self.check_status_bit("updown", 4) == 0:
            self._home_to_top()
        if self.check_status_bit("updown", 4) == 0:
            raise HardwareError(f"Cannot {action}: up/down axis is not homed to top.")

    def _xy_axes(self):
        self._require_axes("x", "y")
        return ("x", "y", "updown") if self.axis_connected("updown") else ("x", "y")

    @staticmethod
    def _check_cancel(cancel):
        if cancel.is_set():
            raise HardwareError("Motor command cancelled.")

    def home_xy_to_center(self, *, allow_without_updown: bool = False, cancel=None) -> tuple[MoveResult, MoveResult]:
        cancel = cancel or Event()
        return self.motors.run_motion(
            "home_xy_center", self._xy_axes(), lambda: self._home_xy_to_center(allow_without_updown, cancel),
            cancel, allow_without_updown=allow_without_updown,
        )

    def _home_xy_to_center(self, allow_without_updown, cancel) -> tuple[MoveResult, MoveResult]:
        self._prepare_xy_motion("home XY to center", allow_without_updown=allow_without_updown)

        start = time.monotonic()
        stop_x = False
        stop_y = False

        while (self.check_status_bit("x", 4) != 0) or (self.check_status_bit("y", 5) != 0):
            self._check_cancel(cancel)
            if time.monotonic() - start > 60.0:
                raise HardwareError("Timed out during negative-limit XY homing pass.")
            if self.check_status_bit("x", 4) != 0 and not stop_x:
                self._client_for_axis("x").move_motor(
                    self.x_axis,
                    target=self.motion_defaults.xy_neg_homing_distance,
                    velocity=self.motion_defaults.changer_speed,
                    wait_for_stop=False,
                    stop_enable=-1,
                    stop_condition=0,
                    relative_mode=True,
                )
                stop_x = True
            if self.check_status_bit("y", 5) != 0 and not stop_y:
                self._client_for_axis("y").move_motor(
                    self.y_axis,
                    target=self.motion_defaults.xy_neg_homing_distance,
                    velocity=self.motion_defaults.changer_speed,
                    wait_for_stop=False,
                    stop_enable=-2,
                    stop_condition=0,
                    relative_mode=True,
                )
                stop_y = True
            time.sleep(0.05)

        if (self.check_status_bit("x", 4) != 0) or (self.check_status_bit("y", 5) != 0):
            raise HardwareError("Homed XY center pass 1 failed: did not hit negative limit switches.")

        start = time.monotonic()
        stop_x = False
        stop_y = False
        while (self.check_status_bit("x", 5) != 0) or (self.check_status_bit("y", 6) != 0):
            self._check_cancel(cancel)
            if time.monotonic() - start > 60.0:
                raise HardwareError("Timed out during positive-limit XY homing pass.")
            if self.check_status_bit("x", 5) != 0 and not stop_x:
                self._client_for_axis("x").move_motor(
                    self.x_axis,
                    target=self.motion_defaults.xy_pos_homing_distance,
                    velocity=self.motion_defaults.changer_speed,
                    wait_for_stop=False,
                    stop_enable=-2,
                    stop_condition=0,
                    relative_mode=True,
                )
                stop_x = True
            if self.check_status_bit("y", 6) != 0 and not stop_y:
                self._client_for_axis("y").move_motor(
                    self.y_axis,
                    target=self.motion_defaults.xy_pos_homing_distance,
                    velocity=self.motion_defaults.changer_speed,
                    wait_for_stop=False,
                    stop_enable=-3,
                    stop_condition=0,
                    relative_mode=True,
                )
                stop_y = True
            time.sleep(0.05)

        if (self.check_status_bit("x", 5) != 0) or (self.check_status_bit("y", 6) != 0):
            raise HardwareError("Homed XY center pass 2 failed: did not hit positive limit switches.")

        x_client = self._client_for_axis("x")
        y_client = self._client_for_axis("y")
        self._check_cancel(cancel)
        x_client.zero_target_pos(self.x_axis)
        self._check_cancel(cancel)
        y_client.zero_target_pos(self.y_axis)
        x_pos = x_client.read_position(self.x_axis)
        y_pos = y_client.read_position(self.y_axis)
        return (
            MoveResult(target=0, final_position=x_pos, success=True),
            MoveResult(target=0, final_position=y_pos, success=True),
        )

    def move_xy_to_corner(self, *, allow_without_updown: bool = False, cancel=None) -> tuple[MoveResult, MoveResult]:
        cancel = cancel or Event()
        return self.motors.run_motion(
            "move_xy_corner", self._xy_axes(), lambda: self._move_xy_to_corner(allow_without_updown, cancel),
            cancel, allow_without_updown=allow_without_updown,
        )

    def _move_xy_to_corner(self, allow_without_updown, cancel) -> tuple[MoveResult, MoveResult]:
        self._prepare_xy_motion("move XY to corner", allow_without_updown=allow_without_updown)

        start = time.monotonic()
        stop_x = False
        stop_y = False
        while (self.check_status_bit("x", 4) != 0) or (self.check_status_bit("y", 5) != 0):
            self._check_cancel(cancel)
            if time.monotonic() - start > 60.0:
                raise HardwareError("Timed out moving XY stage to corner.")
            if self.check_status_bit("x", 4) != 0 and not stop_x:
                self._client_for_axis("x").move_motor(
                    self.x_axis,
                    target=self.motion_defaults.xy_corner_distance,
                    velocity=self.motion_defaults.changer_speed,
                    wait_for_stop=False,
                    stop_enable=-1,
                    stop_condition=0,
                    relative_mode=True,
                )
                stop_x = True
            if self.check_status_bit("y", 5) != 0 and not stop_y:
                self._client_for_axis("y").move_motor(
                    self.y_axis,
                    target=self.motion_defaults.xy_corner_distance,
                    velocity=self.motion_defaults.changer_speed,
                    wait_for_stop=False,
                    stop_enable=-2,
                    stop_condition=0,
                    relative_mode=True,
                )
                stop_y = True
            time.sleep(0.05)

        x_pos = self.read_axis_position("x")
        y_pos = self.read_axis_position("y")
        return (
            MoveResult(target=x_pos, final_position=x_pos, success=True),
            MoveResult(target=y_pos, final_position=y_pos, success=True),
        )

    def move_xy_absolute(self, x_target: int, y_target: int, *, allow_without_updown: bool = False,
                         cancel=None) -> tuple[MoveResult, MoveResult]:
        return self.motors.run_motion(
            "move_xy_absolute", self._xy_axes(),
            lambda: self._move_xy_absolute(x_target, y_target, allow_without_updown), cancel or Event(),
            x_target=x_target, y_target=y_target, allow_without_updown=allow_without_updown,
        )

    def _move_xy_absolute(self, x_target, y_target, allow_without_updown) -> tuple[MoveResult, MoveResult]:
        self._prepare_xy_motion("move XY stage", allow_without_updown=allow_without_updown)
        x_result = self._client_for_axis("x").move_motor(
            self.x_axis,
            target=int(x_target),
            velocity=self.motion_defaults.changer_speed,
            wait_for_stop=False,
            acceleration=483184,
            relative_mode=False,
        )
        y_result = self._client_for_axis("y").move_motor(
            self.y_axis,
            target=int(y_target),
            velocity=self.motion_defaults.changer_speed,
            wait_for_stop=True,
            acceleration=483184,
            relative_mode=False,
        )
        self._client_for_axis("x").wait_for_motor_stop(self.x_axis)
        final_x = self.read_axis_position("x")
        final_y = self.read_axis_position("y")
        return (
            MoveResult(target=x_result.target, final_position=final_x, success=True),
            MoveResult(target=y_result.target, final_position=final_y, success=True),
        )

    def move_axis_relative(self, key: str, delta: int, velocity: int | None = None, *,
                           allow_without_updown: bool = False, cancel=None) -> MoveResult:
        self._require_axes(key)
        axes = (key,)
        if key in ('x', 'y') and (not allow_without_updown or self.axis_connected('updown')):
            self._require_axes('updown')
            axes = (key, 'updown')

        def jog():
            # A single-axis jog must never implicitly home a lowered lift.
            if key in ('x', 'y') and 'updown' in axes and self.check_status_bit('updown', 4) != 1:
                raise HardwareError("Cannot jog XY until the lift top switch is active.")
            return self._move_axis_relative(key, delta, velocity)

        return self.motors.run_motion(
            "jog_axis", axes, jog, cancel or Event(),
            delta=delta, velocity=velocity, allow_without_updown=allow_without_updown,
        )

    def _move_axis_relative(self, key, delta, velocity) -> MoveResult:
        current = self.read_axis_position(key)
        axis = self._axis(key)
        if velocity is None:
            move_velocity = self.motion_defaults.lift_speed_slow if key == "updown" else self.motion_defaults.changer_speed
        else:
            move_velocity = int(velocity)
        return self._client_for_axis(key).move_motor(
            axis,
            target=int(current + delta),
            velocity=move_velocity,
            wait_for_stop=True,
            acceleration=483184,
            relative_mode=False,
        )


class MainWindow(QtWidgets.QMainWindow):
    SLOT_MIN = 1
    SLOT_MAX = 100
    POSITION_TOLERANCE = 1000
    DEFAULT_MANUAL_SPEED_CM_PER_SEC = 1.0
    HIGH_SPEED_CONFIRM_CM_PER_SEC = 10.0
    XY_UI_SPEED_REFERENCE_CM_PER_SEC = 10.0

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("changerWindow")
        self.setWindowTitle("RapidPy Changer XY Control")
        self.config = self._load_config()
        settings_path = _stable_settings_path(Path(self.config.settings_path))
        self._settings_available = settings_path.is_file()
        self.settings_profile = (
            _load_settings_profile(settings_path) if self._settings_available
            else _settings_profile_from_config(settings_path, _new_settings_config())
        )
        self.motion_defaults = self.settings_profile.motion_defaults
        self.SLOT_MIN = self.settings_profile.slot_min
        self.SLOT_MAX = self.settings_profile.slot_max
        self.controller = ChangerStageController(self.settings_profile)
        self._safety_busy = False
        self._startup_started = False
        self._safety_ready = False
        self._command_thread = None
        self.config.calibrations = [HoleCalibration(hole=item.hole, x=item.x, y=item.y) for item in self.settings_profile.calibrations]
        self._port_boxes: dict[str, QtWidgets.QComboBox] = {}
        self._port_status: dict[str, QtWidgets.QLabel] = {}
        self._port_toggle_buttons: dict[str, tuple[QtWidgets.QPushButton, QtWidgets.QPushButton]] = {}
        self._port_row_widgets: dict[str, tuple[QtWidgets.QWidget, ...]] = {}
        self._last_poll_error = ""
        self._switch_labels: dict[str, QtWidgets.QLabel] = {}
        self._current_stage_hole: int | None = None
        self._current_z_pos: int | None = None
        self._position_source = "Unknown"
        self._suppress_speed_confirmations = False
        self._last_confirmed_speed_values: dict[str, int] = {
            "xy": 0,
            "updown": 0,
        }
        self._last_live_positions: dict[str, int | None] = {"x": None, "y": None, "updown": None}
        self._switch_anchor_positions: dict[str, int | None] = {
            "x_load": None,
            "x_center": self.settings_profile.xy_home_x,
            "y_load": None,
            "y_center": self.settings_profile.xy_home_y,
        }
        self._build_ui()
        self._lifecycle = MotorLifecycle(self.controller.motors, stop_workers=self._stop_workers,
                                         shutdown=self.controller.disconnect_sensor)
        self._safety_runner = LifecycleRunner(self)
        self._safety_runner.finished.connect(self._safety_finished)
        self._closeout = MotorCloseoutGuard(self, self._lifecycle, banner=self._safety_banner, log=self._append)
        self._closeout.cancelled.connect(self._close_cancelled)
        self._safety_banner.recover_requested.connect(lambda: self._run_safety(self._lifecycle.recover_now))
        self._apply_compact_font()
        self._apply_module_style_overrides()
        self._configure_accessibility()
        self._preferred_size = (1600, 940)
        self.setMinimumSize(1120, 680)
        self.resize(*self._preferred_size)
        self._load_config_into_widgets()
        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(900)
        self._poll_timer.timeout.connect(self._poll_stage_state)
        self._workspace.setEnabled(False)

    def _load_config(self) -> AppConfig:
        if not CONFIG_PATH.exists():
            return AppConfig()
        try:
            payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return AppConfig()
        calibrations = [HoleCalibration(**item) for item in payload.get("calibrations", []) if isinstance(item, dict)]
        return AppConfig(
            x_port=str(payload.get("x_port", "COM4")),
            y_port=str(payload.get("y_port", "COM5")),
            updown_port=str(payload.get("updown_port", "COM6")),
            sensor_port=str(payload.get("sensor_port", "")),
            updown_disabled=bool(payload.get("updown_disabled", False)),
            settings_path=str(payload.get("settings_path", str(DEFAULT_SETTINGS_PATH))),
            selected_hole=int(payload.get("selected_hole", 1)),
            calibrations=calibrations,
        )

    def _save_config(self) -> None:
        self.config.x_port = self._port_boxes["x"].currentText().strip()
        self.config.y_port = self._port_boxes["y"].currentText().strip()
        self.config.updown_port = self._port_boxes["updown"].currentText().strip()
        self.config.sensor_port = self._port_boxes["sensor"].currentText().strip()
        self.config.updown_disabled = self._xy_only_mode_enabled()
        self.config.settings_path = str(self.settings_profile.path)
        self.config.selected_hole = self.target_hole.value()
        self.config.calibrations = [
            HoleCalibration(hole=hole, x=x_pos, y=y_pos)
            for hole, (x_pos, y_pos) in sorted(self._calibration_map().items())
        ]
        CONFIG_PATH.write_text(json.dumps(asdict(self.config), indent=2), encoding="utf-8")

    def _build_card(self, title_text: str, subtitle_text: str | None = None) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(5)
        title = QtWidgets.QLabel(title_text)
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        if subtitle_text:
            subtitle = QtWidgets.QLabel(subtitle_text)
            subtitle.setObjectName("hint")
            subtitle.setWordWrap(True)
            layout.addWidget(subtitle)
        apply_glass_shadow(card, blur=26, offset_y=6, alpha=26)
        return card, layout

    @staticmethod
    def _make_divider() -> QtWidgets.QFrame:
        line = QtWidgets.QFrame()
        line.setObjectName("divider")
        line.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        return line

    @staticmethod
    def _make_eyebrow(text: str) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("sectionEyebrow")
        return label

    def _apply_compact_font(self) -> None:
        compact_font = QtGui.QFont(self.font())
        compact_size = compact_font.pointSizeF()
        if compact_size > 0:
            compact_font.setPointSizeF(max(9.0, compact_size - 0.4))
            self.setFont(compact_font)

    def _apply_module_style_overrides(self) -> None:
        self.setStyleSheet(CHANGER_GLASS_QSS)

    def _update_header_status(self) -> None:
        axes = ("x", "y") if self._xy_only_mode_enabled() else ("x", "y", "updown")
        connected = [key for key in axes if self.controller.axis_connected(key)]
        if len(connected) == len(axes):
            mode = "XY only" if self._xy_only_mode_enabled() else "XYZ"
            self.header.set_status(f"{mode} connected", "ready")
        elif connected:
            names = {"x": "X", "y": "Y", "updown": "Z"}
            self.header.set_status("Partial: " + "/".join(names[key] for key in connected), "warning")
        else:
            self.header.set_status("Motors offline", "neutral")

    def _stage_limit_instructions(self) -> str:
        return (
            "VB6 limits: XY and Z jogs are entered here as raw counts/s, with live cm/s estimates shown underneath for readability. "
            f"VB6 XY max is {self.motion_defaults.changer_speed} counts/s; XY homing sweeps "
            f"{self.motion_defaults.xy_neg_homing_distance} to {self.motion_defaults.xy_pos_homing_distance} and requires Z top first. "
            "Z top uses bit 4; X load/center use bits 4/5; Y load/center use bits 5/6. "
            f"{self.motion_defaults.lift_speed_fast} counts/s; VB6 references are slow={self.motion_defaults.lift_speed_slow}, "
            f"normal={self.motion_defaults.lift_speed_normal}, fast={self.motion_defaults.lift_speed_fast}."
        )

    def _xy_counts_per_cm(self) -> tuple[float | None, float | None, float | None]:
        x_pitch, y_pitch = self._xy_pitch_counts()
        # VB6 stores XYTable positions column-major. Adjacent X columns are spaced by the
        # staggered-column pitch, while adjacent Y positions inside a column use the full cup pitch.
        x_counts_per_cm = None if x_pitch is None else x_pitch / (TRAY_CUP_PITCH_IN * TRAY_ROW_STEP * 2.54)
        y_counts_per_cm = None if y_pitch is None else y_pitch / (TRAY_CUP_PITCH_IN * 2.54)
        available = [value for value in (x_counts_per_cm, y_counts_per_cm) if value is not None and value > 0]
        average = sum(available) / len(available) if available else None
        return x_counts_per_cm, y_counts_per_cm, average

    def _velocity_raw_scale(self) -> float:
        full_rotation = abs(float(self.motion_defaults.turning_motor_full_rotation))
        one_rps = abs(float(self.motion_defaults.turning_motor_1rps))
        if full_rotation > 0 and one_rps > 0:
            return one_rps / full_rotation
        return 2000.0

    def _raw_velocity_to_position_counts_per_second(self, raw_velocity: int | float) -> float:
        return float(raw_velocity) / self._velocity_raw_scale()

    def _position_counts_per_second_to_raw_velocity(self, position_counts_per_second: float) -> int:
        return max(1, int(round(position_counts_per_second * self._velocity_raw_scale())))

    def _xy_command_speed_for_cm_per_second(self, cm_per_second: float) -> int:
        _x_counts_per_cm, _y_counts_per_cm, average_counts_per_cm = self._xy_counts_per_cm()
        if average_counts_per_cm is None or average_counts_per_cm <= 0:
            scaled = self.motion_defaults.changer_speed * (cm_per_second / self.XY_UI_SPEED_REFERENCE_CM_PER_SEC)
            return max(100_000, min(int(round(scaled)), int(self.motion_defaults.changer_speed)))
        raw_velocity = self._position_counts_per_second_to_raw_velocity(cm_per_second * average_counts_per_cm)
        return max(100_000, min(raw_velocity, int(self.motion_defaults.changer_speed)))

    def _z_counts_for_cm_per_second(self, cm_per_second: float) -> int:
        counts_per_cm = self.settings_profile.updown_motor_1cm
        if counts_per_cm <= 0:
            return max(1, int(round(self.motion_defaults.lift_speed_slow / 5.0)))
        raw_velocity = self._position_counts_per_second_to_raw_velocity(counts_per_cm * cm_per_second)
        return max(1, min(raw_velocity, int(self.motion_defaults.lift_speed_fast)))

    def _max_xy_speed_cm_per_second(self) -> float:
        _x_counts_per_cm, _y_counts_per_cm, average_counts_per_cm = self._xy_counts_per_cm()
        if average_counts_per_cm is None or average_counts_per_cm <= 0:
            return self.XY_UI_SPEED_REFERENCE_CM_PER_SEC
        return max(
            self.HIGH_SPEED_CONFIRM_CM_PER_SEC,
            min(50.0, self._raw_velocity_to_position_counts_per_second(self.motion_defaults.changer_speed) / average_counts_per_cm),
        )

    def _max_z_speed_cm_per_second(self) -> float:
        counts_per_cm = self.settings_profile.updown_motor_1cm
        if counts_per_cm <= 0:
            return 25.0
        return max(
            self.HIGH_SPEED_CONFIRM_CM_PER_SEC,
            min(50.0, self._raw_velocity_to_position_counts_per_second(self.motion_defaults.lift_speed_fast) / counts_per_cm),
        )

    def _default_xy_speed_cm_per_second(self) -> float:
        return min(self.DEFAULT_MANUAL_SPEED_CM_PER_SEC, self._max_xy_speed_cm_per_second())

    def _default_z_speed_cm_per_second(self) -> float:
        return min(self.DEFAULT_MANUAL_SPEED_CM_PER_SEC, self._max_z_speed_cm_per_second())

    def _default_xy_speed_raw(self) -> int:
        return self._xy_command_speed_for_cm_per_second(self._default_xy_speed_cm_per_second())

    def _default_z_speed_raw(self) -> int:
        return self._z_counts_for_cm_per_second(self._default_z_speed_cm_per_second())

    def _safe_jog_step(self) -> int:
        mapping = self._calibration_map()
        candidate_deltas: list[int] = []
        for axis_values in (
            sorted({x_pos for x_pos, _ in mapping.values()}),
            sorted({y_pos for _, y_pos in mapping.values()}),
        ):
            for left, right in zip(axis_values, axis_values[1:]):
                delta = abs(right - left)
                if delta >= 500:
                    candidate_deltas.append(delta)
        if not candidate_deltas:
            return 500
        return max(250, min(5_000, min(candidate_deltas) // 4))

    def _settings_history_dir(self, target: Path) -> Path:
        return target.parent / ".rapidpy_history" / target.stem

    def _create_settings_snapshot(self, target: Path) -> Path | None:
        if not target.exists():
            return None
        history_dir = self._settings_history_dir(target)
        history_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        snapshot = history_dir / f"{timestamp}{target.suffix}"
        counter = 1
        while snapshot.exists():
            snapshot = history_dir / f"{timestamp}_{counter}{target.suffix}"
            counter += 1
        shutil.copy2(target, snapshot)
        return snapshot

    def _format_profile_header(self, profile: SettingsProfile) -> str:
        return f"{profile.path.name} | Cups {len(profile.calibrations)} | Slots {profile.slot_min}-{profile.slot_max}"

    def _format_profile_ids(self, profile: SettingsProfile) -> str:
        return (
            "Motor IDs  X/Y/Z = "
            f"{profile.x_axis.address}/{profile.y_axis.address}/{profile.updown_axis.address}"
        )

    def _format_profile_motion(self, profile: SettingsProfile) -> str:
        motion = profile.motion_defaults
        return (
            f"VB6 limits  XY max {motion.changer_speed:,} | "
            f"Z slow/normal/fast {motion.lift_speed_slow:,}/{motion.lift_speed_normal:,}/{motion.lift_speed_fast:,}"
        )

    def _xy_pitch_counts(self) -> tuple[float | None, float | None]:
        mapping = self._calibration_map()
        if len(mapping) < 4:
            return None, None
        x_deltas: list[int] = []
        y_deltas: list[int] = []

        for hole, (x_pos, y_pos) in mapping.items():
            next_row = hole + 1
            if (hole - self.SLOT_MIN) % TRAY_GRID_ROWS != TRAY_GRID_ROWS - 1 and next_row in mapping:
                _, next_y = mapping[next_row]
                delta_y = abs(next_y - y_pos)
                if delta_y >= 100:
                    y_deltas.append(delta_y)

            next_column = hole + TRAY_GRID_ROWS
            if next_column in mapping:
                next_x, _ = mapping[next_column]
                delta_x = abs(next_x - x_pos)
                if delta_x >= 100:
                    x_deltas.append(delta_x)

        x_pitch = sum(x_deltas) / len(x_deltas) if x_deltas else None
        y_pitch = sum(y_deltas) / len(y_deltas) if y_deltas else None
        return x_pitch, y_pitch

    def _format_xy_velocity_estimate(self, counts_per_second: int) -> str:
        x_counts_per_cm, y_counts_per_cm, _average = self._xy_counts_per_cm()
        command_text = f"{counts_per_second:,} counts/s"
        position_counts_per_second = self._raw_velocity_to_position_counts_per_second(counts_per_second)
        if x_counts_per_cm is None and y_counts_per_cm is None:
            return f"Raw XY command: {command_text}. Estimated cm/s becomes available once multiple cup positions are loaded."
        parts: list[str] = []
        if x_counts_per_cm is not None and x_counts_per_cm > 0:
            parts.append(f"X ~{position_counts_per_second / x_counts_per_cm:,.2f} cm/s")
        if y_counts_per_cm is not None and y_counts_per_cm > 0:
            parts.append(f"Y ~{position_counts_per_second / y_counts_per_cm:,.2f} cm/s")
        return f"Estimated XY actual speed from raw command {command_text}: {', '.join(parts)}"

    def _format_z_velocity_estimate(self, counts_per_second: int) -> str:
        counts_per_cm = self.settings_profile.updown_motor_1cm
        if counts_per_cm <= 0:
            return "Estimated Z actual speed unavailable because UpDownMotor1cm is not set in the loaded INI."
        cm_per_second = self._raw_velocity_to_position_counts_per_second(counts_per_second) / counts_per_cm
        return f"Estimated Z actual speed: ~{cm_per_second:,.2f} cm/s ({counts_per_second:,} counts/s command)"

    def _update_velocity_estimates(self) -> None:
        if hasattr(self, "xy_velocity_estimate"):
            self.xy_velocity_estimate.setText(
                self._format_xy_velocity_estimate(int(self.model_xy_speed.value()))
            )
        if hasattr(self, "z_velocity_estimate"):
            self.z_velocity_estimate.setText(
                self._format_z_velocity_estimate(int(self.model_z_speed.value()))
            )

    def _estimated_speed_cm_per_second(self, key: str, counts_per_second: int) -> float | None:
        position_counts_per_second = self._raw_velocity_to_position_counts_per_second(counts_per_second)
        if key == "xy":
            x_counts_per_cm, y_counts_per_cm, _average = self._xy_counts_per_cm()
            estimates = [
                position_counts_per_second / axis_counts
                for axis_counts in (x_counts_per_cm, y_counts_per_cm)
                if axis_counts is not None and axis_counts > 0
            ]
            if estimates:
                return max(estimates)
            if self.motion_defaults.changer_speed <= 0:
                return None
            return counts_per_second / self.motion_defaults.changer_speed * self._max_xy_speed_cm_per_second()
        counts_per_cm = self.settings_profile.updown_motor_1cm
        if counts_per_cm <= 0:
            return None
        return position_counts_per_second / counts_per_cm

    def _confirm_speed_if_needed(self, key: str, value: int) -> None:
        if self._suppress_speed_confirmations:
            self._last_confirmed_speed_values[key] = value
            return
        estimated_cm_per_second = self._estimated_speed_cm_per_second(key, value)
        if estimated_cm_per_second is None or estimated_cm_per_second < self.HIGH_SPEED_CONFIRM_CM_PER_SEC:
            self._last_confirmed_speed_values[key] = value
            self._update_velocity_estimates()
            return
        previous = self._last_confirmed_speed_values.get(
            key,
            self._default_xy_speed_raw() if key == "xy" else self._default_z_speed_raw(),
        )
        previous_cm_per_second = self._estimated_speed_cm_per_second(key, previous)
        if previous_cm_per_second is not None and previous_cm_per_second >= self.HIGH_SPEED_CONFIRM_CM_PER_SEC:
            self._last_confirmed_speed_values[key] = value
            self._update_velocity_estimates()
            return
        response = QtWidgets.QMessageBox.question(
            self,
            "High Speed Confirmation",
            f"{value:,} counts/s is about {estimated_cm_per_second:.2f} cm/s, which is unusually fast for manual changer motion. Continue?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if response == QtWidgets.QMessageBox.StandardButton.Yes:
            self._last_confirmed_speed_values[key] = value
            self._update_velocity_estimates()
            return
        spinbox = self.model_xy_speed if key == "xy" else self.model_z_speed
        self._suppress_speed_confirmations = True
        spinbox.setValue(previous)
        self._suppress_speed_confirmations = False
        self._update_velocity_estimates()

    def _record_switch_anchor_positions(
        self,
        x_pos: int | None,
        y_pos: int | None,
        switches: dict[str, bool | None],
    ) -> None:
        if x_pos is not None:
            if switches.get("x_load"):
                self._switch_anchor_positions["x_load"] = x_pos
            if switches.get("x_center"):
                self._switch_anchor_positions["x_center"] = x_pos
        if y_pos is not None:
            if switches.get("y_load"):
                self._switch_anchor_positions["y_load"] = y_pos
            if switches.get("y_center"):
                self._switch_anchor_positions["y_center"] = y_pos

    def _infer_xy_from_switches(self, switches: dict[str, bool | None]) -> tuple[int | None, int | None, str]:
        inferred_x: int | None = None
        inferred_y: int | None = None
        sources: list[str] = []
        if switches.get("x_load") and self._switch_anchor_positions["x_load"] is not None:
            inferred_x = self._switch_anchor_positions["x_load"]
            sources.append("X load")
        elif switches.get("x_center") and self._switch_anchor_positions["x_center"] is not None:
            inferred_x = self._switch_anchor_positions["x_center"]
            sources.append("X center")
        if switches.get("y_load") and self._switch_anchor_positions["y_load"] is not None:
            inferred_y = self._switch_anchor_positions["y_load"]
            sources.append("Y load")
        elif switches.get("y_center") and self._switch_anchor_positions["y_center"] is not None:
            inferred_y = self._switch_anchor_positions["y_center"]
            sources.append("Y center")
        if inferred_x is None:
            inferred_x = self._last_live_positions["x"]
        if inferred_y is None:
            inferred_y = self._last_live_positions["y"]
        source_text = "switch anchors" if sources else "last known"
        return inferred_x, inferred_y, source_text

    def _loading_position_active(self, x_pos: int | None, y_pos: int | None, switches: dict[str, bool | None]) -> bool:
        if switches.get("x_load") and switches.get("y_load"):
            return True
        x_anchor = self._switch_anchor_positions["x_load"]
        y_anchor = self._switch_anchor_positions["y_load"]
        if x_pos is None or y_pos is None or x_anchor is None or y_anchor is None:
            return False
        return abs(x_pos - x_anchor) < self.POSITION_TOLERANCE and abs(y_pos - y_anchor) < self.POSITION_TOLERANCE

    def _read_current_position(self) -> None:
        self._poll_stage_state()
        x_text = self.x_pos_label.text()
        y_text = self.y_pos_label.text()
        z_text = self.z_pos_label.text()
        self.stage_status.setText(
            f"Current position ({self._position_source}): X {x_text}, Y {y_text}, Z {z_text}."
        )
        self._append(f"Read current position via {self._position_source}: x={x_text}, y={y_text}, z={z_text}.")

    def _build_current_settings_config(self, base_path: Path | None = None) -> configparser.ConfigParser:
        source_path = base_path or Path(self.settings_path_edit.text().strip() or str(self.settings_profile.path))
        if source_path.exists():
            config = _load_settings_config(source_path)
        else:
            config = _new_settings_config()

        for section_name in ("SampleChanger", "SteppingMotor", "MotorPrograms", "XYTable"):
            if not config.has_section(section_name):
                config.add_section(section_name)

        sample_section = config["SampleChanger"]
        motor_section = config["SteppingMotor"]
        program_section = config["MotorPrograms"]
        table_section = config["XYTable"]

        sample_section["SlotMin"] = str(self.SLOT_MIN)
        sample_section["SlotMax"] = str(self.SLOT_MAX)
        sample_section["OneStep"] = str(self.motion_defaults.one_step)

        motor_section["SampleHoleAlignmentOffset"] = str(self.motion_defaults.sample_hole_alignment_offset)
        motor_section["ChangerSpeed"] = str(self.motion_defaults.changer_speed)
        motor_section["TurnerSpeed"] = str(self.motion_defaults.turner_speed)
        motor_section["TurningMotorFullRotation"] = str(self.motion_defaults.turning_motor_full_rotation)
        motor_section["TurningMotor1rps"] = str(self.motion_defaults.turning_motor_1rps)
        motor_section["LiftSpeedSlow"] = str(self.motion_defaults.lift_speed_slow)
        motor_section["LiftSpeedNormal"] = str(self.motion_defaults.lift_speed_normal)
        motor_section["LiftSpeedFast"] = str(self.motion_defaults.lift_speed_fast)
        motor_section["LiftAcceleration"] = str(self.motion_defaults.lift_acceleration)
        motor_section["MeasPos"] = str(self.motion_defaults.meas_pos)
        motor_section["SampleBottom"] = str(self.motion_defaults.sample_bottom)
        motor_section["SampleTop"] = str(self.motion_defaults.sample_bottom + self.motion_defaults.sample_height)
        motor_section["UpDownTorqueFactor"] = str(self.motion_defaults.updown_torque_factor)
        motor_section["PickupTorqueThrottle"] = str(self.motion_defaults.pickup_torque_throttle)
        motor_section["UpDownMotor1cm"] = str(self.settings_profile.updown_motor_1cm)

        program_section["MotorIDChanger"] = str(self.settings_profile.x_axis.address)
        program_section["MotorIDChangerY"] = str(self.settings_profile.y_axis.address)
        program_section["MotorIDUpDown"] = str(self.settings_profile.updown_axis.address)

        table_section["XYHomeX"] = str(self.settings_profile.xy_home_x)
        table_section["XYHomeY"] = str(self.settings_profile.xy_home_y)
        mapping = self._calibration_map()
        for hole in range(self.SLOT_MIN, self.SLOT_MAX + 1):
            x_key = f"XY{hole}X"
            y_key = f"XY{hole}Y"
            if hole in mapping:
                x_pos, y_pos = mapping[hole]
                table_section[x_key] = str(x_pos)
                table_section[y_key] = str(y_pos)
            else:
                table_section[x_key] = ""
                table_section[y_key] = ""
        return config

    def _write_settings_ini(self, target: Path) -> Path | None:
        config = self._build_current_settings_config(target if target.exists() else self.settings_profile.path)

        snapshot = self._create_settings_snapshot(target)
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            config.write(handle)
        return snapshot

    def _write_settings_json(self, target: Path) -> None:
        config = self._build_current_settings_config(self.settings_profile.path)
        target.write_text(json.dumps(_settings_json_payload_from_config(config), indent=2), encoding="utf-8")

    def _apply_settings_profile(self, profile: SettingsProfile) -> None:
        if profile.slot_min != self.SLOT_MIN or profile.slot_max != self.SLOT_MAX:
            raise ValueError("Loading settings files with a different slot range is not supported by this UI yet.")
        self.controller.apply_settings_profile(profile)
        self.settings_profile = profile
        self.motion_defaults = profile.motion_defaults
        self._settings_available = profile.path.is_file()
        self.config.calibrations = [HoleCalibration(hole=item.hole, x=item.x, y=item.y) for item in profile.calibrations]
        self._switch_anchor_positions["x_center"] = profile.xy_home_x
        self._switch_anchor_positions["y_center"] = profile.xy_home_y
        if hasattr(self, "settings_path_edit"):
            self.settings_path_edit.setText(str(profile.path))
        if hasattr(self, "settings_status"):
            self.settings_status.setText(self._format_profile_header(profile))
        if hasattr(self, "settings_ids_status"):
            self.settings_ids_status.setText(self._format_profile_ids(profile))
        if hasattr(self, "settings_motion_status"):
            self.settings_motion_status.setText(self._format_profile_motion(profile))
        if hasattr(self, "model_xy_speed"):
            self._suppress_speed_confirmations = True
            self.model_xy_speed.setRange(100_000, self.motion_defaults.changer_speed)
            self.model_xy_speed.setValue(self._default_xy_speed_raw())
            self.model_xy_speed.setToolTip(
                "XY manual velocity in raw counts/s. The live text below converts the current raw value into estimated cm/s from the loaded cup spacing."
            )
            self._last_confirmed_speed_values["xy"] = int(self.model_xy_speed.value())
        if hasattr(self, "model_z_speed"):
            self.model_z_speed.setRange(1, self.motion_defaults.lift_speed_fast)
            self.model_z_speed.setValue(self._default_z_speed_raw())
            self.model_z_speed.setToolTip(
                "Z manual velocity in raw counts/s. The live text below converts the current raw value into estimated cm/s using UpDownMotor1cm."
            )
            self._last_confirmed_speed_values["updown"] = int(self.model_z_speed.value())
            self._suppress_speed_confirmations = False
        if hasattr(self, "model_step"):
            self.model_step.setValue(self._safe_jog_step())
        self._update_velocity_estimates()
        if hasattr(self, "target_hole"):
            self.target_hole.setRange(self.SLOT_MIN, self.SLOT_MAX)
        if hasattr(self, "stage_scene"):
            self._update_stage_calibrations()
            self.stage_scene.set_target_hole(self.target_hole.value())
        if hasattr(self, "_profile_limits_note"):
            self._profile_limits_note.setText(self._stage_limit_instructions())

    def _browse_settings_file(self) -> None:
        file_name, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Load Changer Settings",
            str(Path(self.settings_path_edit.text()).parent if self.settings_path_edit.text() else DEFAULT_SETTINGS_PATH.parent),
            "Settings Files (*.ini *.json);;INI Files (*.ini);;JSON Files (*.json);;All Files (*)",
        )
        if not file_name:
            return
        self._load_settings_file(Path(file_name))

    def _save_settings_file(self) -> None:
        target = _stable_settings_path(Path(self.settings_path_edit.text().strip() or str(self.settings_profile.path)))
        if target.suffix.lower() != ".ini":
            target = target.with_suffix(".ini")
            self.settings_path_edit.setText(str(target))
        try:
            snapshot = self._write_settings_ini(target)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Save Settings Error", str(exc))
            return
        self.settings_profile = _load_settings_profile(target)
        self._apply_settings_profile(self.settings_profile)
        self._save_config()
        if snapshot is None:
            self._append(f"Saved changer settings to {target}.")
        else:
            self._append(f"Saved changer settings to {target} after snapshotting {snapshot.name}.")

    def _save_settings_file_as(self) -> None:
        selected, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save Changer Settings",
            str(self.settings_profile.path.with_suffix(".ini")),
            "INI Files (*.ini);;All Files (*)",
        )
        if not selected:
            return
        target = _stable_settings_path(Path(selected))
        self.settings_path_edit.setText(str(target))
        try:
            snapshot = self._write_settings_ini(target)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Save Settings Error", str(exc))
            return
        self.settings_profile = _load_settings_profile(target)
        self._apply_settings_profile(self.settings_profile)
        self._save_config()
        if snapshot is None:
            self._append(f"Saved changer settings copy to {target}.")
        else:
            self._append(f"Saved changer settings copy to {target} after snapshotting {snapshot.name}.")

    def _load_settings_file(self, path: Path | None = None) -> None:
        target_path = Path(path or self.settings_path_edit.text().strip() or DEFAULT_SETTINGS_PATH)
        try:
            profile = _load_settings_profile(target_path)
            self._apply_settings_profile(profile)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Load Settings Error", str(exc))
            return
        self._append(f"Loaded changer settings from {target_path}.")
        self._save_config()
        self._poll_stage_state()

    def _export_settings_json(self) -> None:
        selected, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Changer Settings As JSON",
            str(self.settings_profile.path.with_suffix(".json")),
            "JSON Files (*.json)",
        )
        if not selected:
            return
        target = Path(selected)
        try:
            self._write_settings_json(target)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Export JSON Error", str(exc))
            return
        self._append(f"Exported changer settings JSON to {target}.")

    def _import_settings_json(self) -> None:
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Import Changer Settings JSON",
            str(self.settings_profile.path.with_suffix(".json")),
            "JSON Files (*.json)",
        )
        if not selected:
            return
        self._load_settings_file(Path(selected))

    def _set_port_toggle_state(self, key: str, connected: bool) -> None:
        buttons = self._port_toggle_buttons.get(key)
        if buttons is None:
            return
        on_button, off_button = buttons
        on_button.setChecked(connected)
        off_button.setChecked(not connected)

    def _build_port_row(self, layout: QtWidgets.QGridLayout, row: int, key: str, label_text: str) -> None:
        label = QtWidgets.QLabel(label_text)
        label.setMinimumWidth(62)
        combo = QtWidgets.QComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        combo.setMinimumWidth(68)
        combo.setFixedHeight(25)
        combo.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        combo.setAccessibleName(f"{label_text} COM port")
        status = QtWidgets.QLabel("Off")
        status.setObjectName("portStatus")
        status.setAlignment(QtCore.Qt.AlignCenter)
        status.setMinimumWidth(54)
        status.setFixedHeight(22)
        status.setAccessibleName(f"{label_text} connection status")

        toggle_group = QtWidgets.QWidget()
        toggle_group.setObjectName("portToggleGroup")
        toggle_layout = QtWidgets.QHBoxLayout(toggle_group)
        toggle_layout.setContentsMargins(2, 2, 2, 2)
        toggle_layout.setSpacing(2)

        on_button = QtWidgets.QPushButton("On")
        on_button.setObjectName("portToggle")
        on_button.setCheckable(True)
        on_button.setAutoExclusive(True)
        on_button.setAccessibleName(f"Connect {label_text}")
        off_button = QtWidgets.QPushButton("Off")
        off_button.setObjectName("portToggle")
        off_button.setCheckable(True)
        off_button.setAutoExclusive(True)
        off_button.setChecked(True)
        off_button.setAccessibleName(f"Disconnect {label_text}")
        on_button.clicked.connect(lambda: self._connect_port(key))
        off_button.clicked.connect(lambda: self._disconnect_port(key))
        toggle_layout.addWidget(on_button)
        toggle_layout.addWidget(off_button)

        layout.addWidget(label, 2 * row, 0)
        layout.addWidget(status, 2 * row, 1)
        layout.addWidget(combo, 2 * row + 1, 0)
        layout.addWidget(toggle_group, 2 * row + 1, 1)
        self._port_boxes[key] = combo
        self._port_status[key] = status
        self._port_toggle_buttons[key] = (on_button, off_button)
        self._port_row_widgets[key] = (label, combo, toggle_group)

    def _xy_only_mode_enabled(self) -> bool:
        return bool(hasattr(self, "disable_updown_check") and self.disable_updown_check.isChecked())

    def _apply_updown_mode(self) -> None:
        disabled = self._xy_only_mode_enabled()

        for widget in self._port_row_widgets.get("updown", ()):  # Z port row
            widget.setEnabled(not disabled)

        for widget in (
            getattr(self, "home_top_btn", None),
            getattr(self, "model_z_speed", None),
            getattr(self, "model_z_minus_btn", None),
            getattr(self, "model_z_plus_btn", None),
            getattr(self, "model_home_z_btn", None),
        ):
            if widget is not None:
                widget.setEnabled(not disabled)

        if hasattr(self, "z_velocity_estimate"):
            if disabled:
                self.z_velocity_estimate.setText("Up/down disabled. XY-only mode leaves Z jog and Z homing offline.")
            else:
                self._update_velocity_estimates()

        if hasattr(self, "updown_mode_status"):
            if disabled:
                self.updown_mode_status.setText("XY-only mode active: up/down controls are disabled and XY motion will not require Z.")
            else:
                self.updown_mode_status.setText("Up/down enabled: Z homing and Z jog controls are available when connected.")
            _set_widget_status(self.updown_mode_status, "warning" if disabled else "neutral")

        if hasattr(self, "_safety_interlock_frame"):
            _set_widget_status(self._safety_interlock_frame, "warning" if disabled else "neutral")

        if hasattr(self, "_mode_chip"):
            self._mode_chip.setText("XY-only (Z bypassed)" if disabled else "Up/Down enabled")
            _set_widget_status(self._mode_chip, "warning" if disabled else "neutral")

        if disabled:
            if "updown" in self._port_status:
                self._port_status["updown"].setText("Disabled")
                _set_widget_status(self._port_status["updown"], "warning")
            if "z_top" in self._switch_labels:
                self._switch_labels["z_top"].setText("Disabled")
                _set_widget_status(self._switch_labels["z_top"], "warning")
            if hasattr(self, "z_pos_label"):
                self.z_pos_label.setText("--")

    def _on_disable_updown_toggled(self, checked: bool) -> None:
        def finish():
            self.disable_updown_check.blockSignals(True)
            self.disable_updown_check.setChecked(checked)
            self.disable_updown_check.blockSignals(False)
            self._apply_updown_mode()
            self._save_config()
            self._append("XY-only mode enabled after operator confirmation." if checked else "Up/down control re-enabled.")

        if checked:
            response = QtWidgets.QMessageBox.question(
                self,
                "Enable XY-Only Mode?",
                "Disable Up/Down will isolate XY control from the Z axis.\n\n"
                "Confirm that this test is intentionally running without up/down control and that the sample holder rod is raised clear above the XY stage.\n\n"
                "Enable XY-only mode?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            if response != QtWidgets.QMessageBox.StandardButton.Yes:
                self.disable_updown_check.blockSignals(True)
                self.disable_updown_check.setChecked(False)
                self.disable_updown_check.blockSignals(False)
                self._apply_updown_mode()
                return
            if self.controller.axis_port("updown"):
                self.disable_updown_check.blockSignals(True)
                self.disable_updown_check.setChecked(False)
                self.disable_updown_check.blockSignals(False)
                self._disconnect_port("updown", after=finish)
                return
        finish()
        self._poll_stage_state()

    def _fit_to_screen(self, screen: QtGui.QScreen | None = None) -> None:
        """Bounds-guard hook: size to the working area instead of the compact default."""
        self._preferred_size = fit_workspace_window(self, self._preferred_size, screen=screen)

    def _build_kpi_tile(self, caption: str, value_label: QtWidgets.QLabel, unit_text: str = "") -> QtWidgets.QFrame:
        tile = QtWidgets.QFrame()
        tile.setObjectName("kpiTile")
        tile_layout = QtWidgets.QVBoxLayout(tile)
        tile_layout.setContentsMargins(8, 5, 8, 5)
        tile_layout.setSpacing(1)
        top_row = QtWidgets.QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(4)
        cap = QtWidgets.QLabel(caption)
        cap.setObjectName("kpiCaption")
        top_row.addWidget(cap)
        top_row.addStretch(1)
        if unit_text:
            unit = QtWidgets.QLabel(unit_text)
            unit.setObjectName("kpiUnit")
            top_row.addWidget(unit)
        tile_layout.addLayout(top_row)
        tile_layout.addWidget(value_label)
        return tile

    @staticmethod
    def _build_legend_item(swatch_hex: str, text: str) -> QtWidgets.QWidget:
        holder = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        dot = QtWidgets.QLabel()
        dot.setFixedSize(9, 9)
        dot.setStyleSheet(
            f"background: {swatch_hex}; border: 1px solid rgba(38, 30, 33, 0.30); border-radius: 4px;"
        )
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("legendItem")
        row.addWidget(dot)
        row.addWidget(lbl)
        return holder

    def _build_ui(self) -> None:
        root = QtWidgets.QWidget(self)
        self._workspace = root
        shell = QtWidgets.QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(10)
        workspace = QtWidgets.QWidget(self)
        workspace_layout = QtWidgets.QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        self._safety_banner = SafetyBanner(workspace)
        self._safety_banner.label.setWordWrap(True)
        workspace_layout.addWidget(self._safety_banner)
        workspace_layout.addWidget(root, 1)
        self.menuBar().addMenu("File").addAction("Exit", self.close)
        self.header = install_glass_shell(
            self,
            workspace,
            title="Changer XY Control",
            subtitle="Stage-first sample changer · X/Y/Z telemetry, limit switches, tray map, and cup calibration",
            margins=10,
        )
        self._mode_chip = QtWidgets.QLabel("Up/Down enabled")
        self._mode_chip.setObjectName("statusChip")
        self._mode_chip.setAccessibleName("Up/down mode")
        self._mode_chip.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        self.header.trailing.addWidget(self._mode_chip)

        # ── Left column: Stage Controls, Connections & Safety, Console ──
        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        left_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        left_scroll.setMinimumWidth(330)
        left_scroll.setMaximumWidth(366)
        left_host = QtWidgets.QWidget()
        left_scroll.setWidget(left_host)
        left = QtWidgets.QVBoxLayout(left_host)
        left.setContentsMargins(0, 0, 2, 2)
        left.setSpacing(6)

        # Stage Controls card
        motion_card, motion_layout = self._build_card(
            "Stage Controls",
            "Home Z first if the quartz rod is not clear, then move XY.",
        )
        cup_row = QtWidgets.QHBoxLayout()
        cup_row.setContentsMargins(0, 0, 0, 0)
        cup_row.setSpacing(7)
        cup_lbl = QtWidgets.QLabel("Active Cup")
        self.target_hole = QtWidgets.QSpinBox()
        self.target_hole.setRange(self.SLOT_MIN, self.SLOT_MAX)
        self.target_hole.setFixedHeight(26)
        cup_row.addWidget(cup_lbl)
        cup_row.addWidget(self.target_hole, stretch=1)
        motion_layout.addLayout(cup_row)

        commands = QtWidgets.QGridLayout()
        commands.setContentsMargins(0, 1, 0, 0)
        commands.setHorizontalSpacing(6)
        commands.setVerticalSpacing(5)
        self.goto_btn = QtWidgets.QPushButton("Move To Cup")
        self.goto_btn.setObjectName("accent")
        self.goto_btn.setFixedHeight(28)
        self.home_top_btn = QtWidgets.QPushButton("Home Z")
        self.home_top_btn.setObjectName("secondaryTint")
        self.home_center_btn = QtWidgets.QPushButton("Home XY")
        self.home_center_btn.setObjectName("secondaryTint")
        self.corner_btn = QtWidgets.QPushButton("Load")
        self.refresh_live_btn = QtWidgets.QPushButton("Refresh")
        for btn in (self.home_top_btn, self.home_center_btn, self.corner_btn, self.refresh_live_btn):
            btn.setFixedHeight(26)
        commands.addWidget(self.goto_btn, 0, 0, 1, 2)
        commands.addWidget(self.home_top_btn, 1, 0)
        commands.addWidget(self.home_center_btn, 1, 1)
        commands.addWidget(self.corner_btn, 2, 0)
        commands.addWidget(self.refresh_live_btn, 2, 1)
        motion_layout.addLayout(commands)
        left.addWidget(motion_card)

        # Connections & Safety card
        connections_card, connections_layout = self._build_card("Connections & Safety")
        toolbar = QtWidgets.QGridLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(4)
        self.refresh_ports_btn = QtWidgets.QPushButton("Refresh Ports")
        self.read_status_btn = QtWidgets.QPushButton("Read Switches")
        self.read_position_btn = QtWidgets.QPushButton("Read Position")
        for btn in (self.refresh_ports_btn, self.read_status_btn, self.read_position_btn):
            btn.setObjectName("compactTool")
            btn.setFixedHeight(25)
        toolbar.addWidget(self.refresh_ports_btn, 0, 0, 1, 2)
        toolbar.addWidget(self.read_status_btn, 1, 0)
        toolbar.addWidget(self.read_position_btn, 1, 1)
        connections_layout.addLayout(toolbar)

        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 1, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)
        grid.setColumnStretch(0, 1)
        self._build_port_row(grid, 0, "x", "X Motor")
        self._build_port_row(grid, 1, "y", "Y Motor")
        self._build_port_row(grid, 2, "updown", "Z Axis")
        self._build_port_row(grid, 3, "sensor", "Reference")
        connections_layout.addLayout(grid)

        connections_layout.addWidget(self._make_divider())

        self._safety_interlock_frame = QtWidgets.QFrame()
        self._safety_interlock_frame.setObjectName("safetyInterlock")
        safety_layout = QtWidgets.QVBoxLayout(self._safety_interlock_frame)
        safety_layout.setContentsMargins(7, 4, 7, 4)
        safety_layout.setSpacing(2)
        self.disable_updown_check = QtWidgets.QCheckBox("Disable Up/Down")
        self.disable_updown_check.setObjectName("updownModeCheckBox")
        self.disable_updown_check.setToolTip(
            "Isolate XY control from the Z axis for testing. This disables Z connection and Z jog/home controls and lets XY motion proceed without Z."
        )
        self.updown_mode_status = QtWidgets.QLabel()
        self.updown_mode_status.setObjectName("tableHint")
        self.updown_mode_status.setWordWrap(True)
        safety_layout.addWidget(self.disable_updown_check)
        safety_layout.addWidget(self.updown_mode_status)
        connections_layout.addWidget(self._safety_interlock_frame)
        left.addWidget(connections_card)

        # Console card (fills remaining left column height cleanly)
        console_card, console_layout = self._build_card("Activity Console")
        self.console = QtWidgets.QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setObjectName("console")
        self.console.setMinimumHeight(64)
        self.console.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Ignored
        )
        console_layout.addWidget(self.console, stretch=1)
        left.addWidget(console_card, stretch=1)

        # ── Center column: Live Telemetry Hero + Stage Model ──
        center_host = QtWidgets.QWidget()
        center_host.setMinimumWidth(460)
        center_layout = QtWidgets.QVBoxLayout(center_host)
        center_layout.setContentsMargins(0, 0, 0, 2)
        center_layout.setSpacing(8)

        # Live Telemetry & Limit Interlocks hero card (largest & top while live)
        live_hero = QtWidgets.QFrame()
        live_hero.setObjectName("liveHeroCard")
        apply_glass_shadow(live_hero, blur=26, offset_y=6, alpha=26)
        hero_layout = QtWidgets.QVBoxLayout(live_hero)
        hero_layout.setContentsMargins(11, 8, 11, 8)
        hero_layout.setSpacing(6)

        hero_top = QtWidgets.QHBoxLayout()
        hero_top.setContentsMargins(0, 0, 0, 0)
        hero_top.setSpacing(8)
        hero_top.addWidget(self._make_eyebrow("STAGE TELEMETRY"))
        hero_top.addStretch(1)
        source_caption = QtWidgets.QLabel("Source:")
        source_caption.setObjectName("hint")
        self.position_source_label = QtWidgets.QLabel("Unknown")
        self.position_source_label.setObjectName("statusChip")
        hero_top.addWidget(source_caption)
        hero_top.addWidget(self.position_source_label)
        hero_layout.addLayout(hero_top)

        self.x_pos_label = QtWidgets.QLabel("--")
        self.x_pos_label.setObjectName("heroValue")
        self.y_pos_label = QtWidgets.QLabel("--")
        self.y_pos_label.setObjectName("heroValue")
        self.z_pos_label = QtWidgets.QLabel("--")
        self.z_pos_label.setObjectName("heroValue")
        self.current_hole_label = QtWidgets.QLabel("Unknown")
        self.current_hole_label.setObjectName("heroCupValue")

        kpi_row = QtWidgets.QHBoxLayout()
        kpi_row.setContentsMargins(0, 0, 0, 0)
        kpi_row.setSpacing(7)
        kpi_row.addWidget(self._build_kpi_tile("X POS", self.x_pos_label, "counts"), stretch=1)
        kpi_row.addWidget(self._build_kpi_tile("Y POS", self.y_pos_label, "counts"), stretch=1)
        kpi_row.addWidget(self._build_kpi_tile("Z POS", self.z_pos_label, "counts"), stretch=1)
        kpi_row.addWidget(self._build_kpi_tile("NEAREST CUP", self.current_hole_label), stretch=1)
        hero_layout.addLayout(kpi_row)

        hero_layout.addWidget(self._make_divider())

        switches_bar = QtWidgets.QHBoxLayout()
        switches_bar.setContentsMargins(0, 0, 0, 0)
        switches_bar.setSpacing(6)
        switch_rows = (
            ("z_top", "Z TOP"),
            ("x_load", "X LOAD"),
            ("x_center", "X CENTER"),
            ("y_load", "Y LOAD"),
            ("y_center", "Y CENTER"),
        )
        for key, title in switch_rows:
            sw_tile = QtWidgets.QFrame()
            sw_tile.setObjectName("switchTile")
            sw_layout = QtWidgets.QVBoxLayout(sw_tile)
            sw_layout.setContentsMargins(5, 3, 5, 4)
            sw_layout.setSpacing(2)
            cap = QtWidgets.QLabel(title)
            cap.setObjectName("switchCaption")
            cap.setAlignment(QtCore.Qt.AlignCenter)
            label = QtWidgets.QLabel("Unknown")
            label.setObjectName("switchValue")
            label.setAlignment(QtCore.Qt.AlignCenter)
            _set_widget_status(label, "unavailable")
            self._switch_labels[key] = label
            sw_layout.addWidget(cap)
            sw_layout.addWidget(label)
            switches_bar.addWidget(sw_tile, stretch=1)
        hero_layout.addLayout(switches_bar)
        center_layout.addWidget(live_hero)

        # Stage Model card (dominant tray view)
        stage_card = QtWidgets.QFrame()
        stage_card.setObjectName("card")
        apply_glass_shadow(stage_card, blur=26, offset_y=6, alpha=26)
        stage_layout = QtWidgets.QVBoxLayout(stage_card)
        stage_layout.setContentsMargins(11, 9, 11, 9)
        stage_layout.setSpacing(5)

        stage_hdr = QtWidgets.QHBoxLayout()
        stage_hdr.setContentsMargins(0, 0, 0, 0)
        stage_hdr.setSpacing(8)
        stage_title = QtWidgets.QLabel("Stage Model")
        stage_title.setObjectName("cardTitle")
        stage_hdr.addWidget(stage_title)
        stage_hdr.addStretch(1)
        stage_hdr.addWidget(self._build_legend_item(GLASS.teal, "Calibrated"))
        stage_hdr.addWidget(self._build_legend_item(GLASS.gold, "Target"))
        stage_hdr.addWidget(self._build_legend_item(GLASS.maroon, "Live"))
        stage_hdr.addWidget(self._build_legend_item("#592f24", "Drop #46"))
        stage_layout.addLayout(stage_hdr)

        stage_help_text = (
            "Click a cup to choose the next target. Double-click a cup to run the same move as the Move To Cup button. "
            "Click the LOAD marker to select the loading corner and double-click it to move there. Click the center drop hole to select center and double-click it to home XY to center. "
            "Use clicks and double-clicks to work between LOAD, center, and the numbered cups. Use the side panels for connections, motion tuning, jogs, and calibration. "
            + self._stage_limit_instructions()
        )

        self.stage_scene = StageScene(self.SLOT_MIN, self.SLOT_MAX)
        self.stage_scene.setToolTip(stage_help_text)
        self.stage_status = QtWidgets.QLabel(
            "Click a cup to select it. Double-click a cup to move there. LOAD and center markers also respond to click and double-click."
        )
        self.stage_status.setObjectName("mapStatus")
        self.stage_status.setWordWrap(True)
        self.stage_status.setMinimumHeight(34)
        self.stage_status.setToolTip(stage_help_text)
        stage_layout.addWidget(self.stage_scene, stretch=1)
        stage_layout.addWidget(self.stage_status)
        center_layout.addWidget(stage_card, stretch=1)

        # ── Right column: Velocity & Jog + Tabbed Calibration Sheet / INI Profile ──
        right_host = QtWidgets.QWidget()
        right_host.setMinimumWidth(346)
        right_host.setMaximumWidth(416)
        right = QtWidgets.QVBoxLayout(right_host)
        right.setContentsMargins(0, 0, 0, 2)
        right.setSpacing(8)

        # Velocity & Jog card
        tuning_card = QtWidgets.QFrame()
        tuning_card.setObjectName("card")
        apply_glass_shadow(tuning_card, blur=26, offset_y=6, alpha=26)
        tuning_layout = QtWidgets.QVBoxLayout(tuning_card)
        tuning_layout.setContentsMargins(11, 10, 11, 10)
        tuning_layout.setSpacing(6)

        tuning_hdr = QtWidgets.QHBoxLayout()
        tuning_hdr.setContentsMargins(0, 0, 0, 0)
        tuning_hdr.setSpacing(6)
        tuning_title = QtWidgets.QLabel("Velocity & Manual Jog")
        tuning_title.setObjectName("cardTitle")
        self.model_help_btn = QtWidgets.QToolButton()
        self.model_help_btn.setObjectName("helpBtn")
        self.model_help_btn.setText("?")
        self.model_help_btn.setAutoRaise(False)
        self.model_help_btn.setToolTip(stage_help_text)
        tuning_hdr.addWidget(tuning_title)
        tuning_hdr.addStretch(1)
        tuning_hdr.addWidget(self.model_help_btn)
        tuning_layout.addLayout(tuning_hdr)

        self.model_xy_speed = QtWidgets.QSpinBox()
        self.model_xy_speed.setRange(100_000, self.motion_defaults.changer_speed)
        self.model_xy_speed.setSingleStep(100_000)
        self.model_xy_speed.setGroupSeparatorShown(True)
        self.model_xy_speed.setFixedHeight(27)
        self.model_xy_speed.setValue(self._default_xy_speed_raw())
        self.model_xy_speed.setToolTip(
            "XY manual velocity in raw counts/s. The live text below converts the current raw value into estimated cm/s from the loaded cup spacing."
        )
        self.model_xy_speed.setWhatsThis(self.model_xy_speed.toolTip())
        self.xy_velocity_estimate = QtWidgets.QLabel()
        self.xy_velocity_estimate.setObjectName("tableHint")
        self.xy_velocity_estimate.setWordWrap(True)
        self.xy_velocity_estimate.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.MinimumExpanding
        )
        self.xy_velocity_estimate.setMinimumHeight(34)

        self.model_z_speed = QtWidgets.QSpinBox()
        self.model_z_speed.setRange(1, self.motion_defaults.lift_speed_fast)
        self.model_z_speed.setSingleStep(max(1, self.settings_profile.updown_motor_1cm // 10, 10))
        self.model_z_speed.setGroupSeparatorShown(True)
        self.model_z_speed.setFixedHeight(26)
        self.model_z_speed.setValue(self._default_z_speed_raw())
        self.model_z_speed.setToolTip(
            "Z manual velocity in raw counts/s. The live text below converts the current raw value into estimated cm/s using UpDownMotor1cm."
        )
        self.model_z_speed.setWhatsThis(self.model_z_speed.toolTip())
        self.z_velocity_estimate = QtWidgets.QLabel()
        self.z_velocity_estimate.setObjectName("tableHint")
        self.z_velocity_estimate.setWordWrap(True)
        self.z_velocity_estimate.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.MinimumExpanding
        )
        self.z_velocity_estimate.setMinimumHeight(26)

        self.model_step = QtWidgets.QSpinBox()
        self.model_step.setRange(100, 2_000_000)
        self.model_step.setSingleStep(100)
        self.model_step.setFixedHeight(26)
        self.model_step.setValue(self._safe_jog_step())
        self.model_step.setToolTip(
            "Relative jog distance in counts. This starts at roughly a quarter of one stored cup pitch for safer manual motion."
        )

        params_grid = QtWidgets.QGridLayout()
        params_grid.setContentsMargins(0, 0, 0, 0)
        params_grid.setHorizontalSpacing(8)
        params_grid.setVerticalSpacing(4)
        params_grid.addWidget(QtWidgets.QLabel("XY velocity"), 0, 0)
        params_grid.addWidget(self.model_xy_speed, 0, 1)
        params_grid.addWidget(self.xy_velocity_estimate, 1, 0, 1, 2)
        params_grid.addWidget(QtWidgets.QLabel("Z velocity"), 2, 0)
        params_grid.addWidget(self.model_z_speed, 2, 1)
        params_grid.addWidget(self.z_velocity_estimate, 3, 0, 1, 2)
        params_grid.addWidget(QtWidgets.QLabel("Jog step"), 4, 0)
        params_grid.addWidget(self.model_step, 4, 1)
        params_grid.setColumnStretch(1, 1)
        tuning_layout.addLayout(params_grid)

        tuning_layout.addWidget(self._make_divider())
        tuning_layout.addWidget(self._make_eyebrow("RELATIVE JOG & HOMING"))

        self.model_x_minus_btn = QtWidgets.QPushButton("X-")
        self.model_x_plus_btn = QtWidgets.QPushButton("X+")
        self.model_y_minus_btn = QtWidgets.QPushButton("Y-")
        self.model_y_plus_btn = QtWidgets.QPushButton("Y+")
        self.model_z_minus_btn = QtWidgets.QPushButton("Z-")
        self.model_z_plus_btn = QtWidgets.QPushButton("Z+")
        self.model_home_xy_btn = QtWidgets.QPushButton("Home XY")
        self.model_home_xy_btn.setObjectName("secondaryTint")
        self.model_home_z_btn = QtWidgets.QPushButton("Home Z")
        self.model_home_z_btn.setObjectName("secondaryTint")

        jog_grid = QtWidgets.QGridLayout()
        jog_grid.setContentsMargins(0, 0, 0, 0)
        jog_grid.setHorizontalSpacing(5)
        jog_grid.setVerticalSpacing(5)
        for btn in (
            self.model_x_minus_btn,
            self.model_x_plus_btn,
            self.model_y_minus_btn,
            self.model_y_plus_btn,
            self.model_z_minus_btn,
            self.model_z_plus_btn,
            self.model_home_z_btn,
        ):
            btn.setFixedHeight(27)
        self.model_home_xy_btn.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding
        )
        jog_grid.addWidget(self.model_x_minus_btn, 0, 0)
        jog_grid.addWidget(self.model_x_plus_btn, 0, 1)
        jog_grid.addWidget(self.model_home_xy_btn, 0, 2, 2, 1)
        jog_grid.addWidget(self.model_y_minus_btn, 1, 0)
        jog_grid.addWidget(self.model_y_plus_btn, 1, 1)
        jog_grid.addWidget(self.model_z_minus_btn, 2, 0)
        jog_grid.addWidget(self.model_z_plus_btn, 2, 1)
        jog_grid.addWidget(self.model_home_z_btn, 2, 2)
        jog_grid.setColumnStretch(0, 1)
        jog_grid.setColumnStretch(1, 1)
        jog_grid.setColumnStretch(2, 1)
        tuning_layout.addLayout(jog_grid)
        right.addWidget(tuning_card)

        # Tabbed lower panel: Cup Calibration & Sheet | Settings Profile (INI / JSON)
        self._right_tabs = QtWidgets.QTabWidget()
        self._right_tabs.setObjectName("rightTabs")
        apply_glass_shadow(self._right_tabs, blur=24, offset_y=5, alpha=22)

        # Tab 1: Cup Calibration & Position Sheet
        cal_tab = QtWidgets.QWidget()
        cal_tab_layout = QtWidgets.QVBoxLayout(cal_tab)
        cal_tab_layout.setContentsMargins(10, 10, 10, 10)
        cal_tab_layout.setSpacing(6)

        cal_actions = QtWidgets.QHBoxLayout()
        cal_actions.setContentsMargins(0, 0, 0, 0)
        cal_actions.setSpacing(6)
        self.capture_btn = QtWidgets.QPushButton("Capture XY")
        self.capture_btn.setObjectName("accent")
        self.capture_btn.setFixedHeight(28)
        self.clear_calibration_btn = QtWidgets.QPushButton("Clear Cup")
        self.clear_calibration_btn.setFixedHeight(28)
        self.calibration_summary = QtWidgets.QLabel("0 calibrated cups")
        self.calibration_summary.setObjectName("statusChip")
        _set_widget_status(self.calibration_summary, "ready")
        cal_actions.addWidget(self.capture_btn, stretch=1)
        cal_actions.addWidget(self.clear_calibration_btn)
        cal_actions.addWidget(self.calibration_summary)
        cal_tab_layout.addLayout(cal_actions)

        self.cup_table_summary = QtWidgets.QLabel("0 cups stored. Capture XY or edit counts directly.")
        self.cup_table_summary.setObjectName("tableHint")
        self.cup_table_summary.setWordWrap(True)
        cal_tab_layout.addWidget(self.cup_table_summary)

        self.cup_table = QtWidgets.QTableWidget(self.SLOT_MAX - self.SLOT_MIN + 1, 3)
        self.cup_table.setObjectName("cupTable")
        self.cup_table.setHorizontalHeaderLabels(["Cup", "X (counts)", "Y (counts)"])
        self.cup_table.verticalHeader().setVisible(False)
        self.cup_table.verticalHeader().setDefaultSectionSize(23)
        self.cup_table.setAlternatingRowColors(True)
        self.cup_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.cup_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.cup_table.setEditTriggers(
            QtWidgets.QAbstractItemView.DoubleClicked
            | QtWidgets.QAbstractItemView.EditKeyPressed
            | QtWidgets.QAbstractItemView.SelectedClicked
        )
        self.cup_table.setMinimumHeight(150)
        cup_header = self.cup_table.horizontalHeader()
        cup_header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        cup_header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        cup_header.setSectionResizeMode(2, QtWidgets.QHeaderView.Stretch)
        cal_tab_layout.addWidget(self.cup_table, stretch=1)
        self._right_tabs.addTab(cal_tab, "Cup Calibration")

        # Tab 2: Settings Profile (INI / JSON)
        profile_scroll = QtWidgets.QScrollArea()
        profile_scroll.setObjectName("panelScroll")
        profile_scroll.setWidgetResizable(True)
        profile_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        profile_tab = QtWidgets.QWidget()
        profile_scroll.setWidget(profile_tab)
        profile_layout = QtWidgets.QVBoxLayout(profile_tab)
        profile_layout.setContentsMargins(10, 10, 10, 10)
        profile_layout.setSpacing(6)

        profile_layout.addWidget(self._make_eyebrow("VB6 SETTINGS PROFILE"))
        settings_row = QtWidgets.QHBoxLayout()
        settings_row.setContentsMargins(0, 0, 0, 0)
        settings_row.setSpacing(5)
        self.settings_path_edit = QtWidgets.QLineEdit(str(self.settings_profile.path))
        self.settings_path_edit.setReadOnly(True)
        self.settings_path_edit.setFixedHeight(27)
        self.browse_settings_btn = QtWidgets.QPushButton("Browse")
        self.browse_settings_btn.setFixedHeight(27)
        settings_row.addWidget(self.settings_path_edit, stretch=1)
        settings_row.addWidget(self.browse_settings_btn)
        profile_layout.addLayout(settings_row)

        settings_actions = QtWidgets.QHBoxLayout()
        settings_actions.setContentsMargins(0, 0, 0, 0)
        settings_actions.setSpacing(5)
        self.load_settings_btn = QtWidgets.QPushButton("Reload Settings")
        self.save_settings_btn = QtWidgets.QPushButton("Save INI")
        self.save_settings_btn.setObjectName("accent")
        self.save_settings_as_btn = QtWidgets.QPushButton("Save INI As")
        for btn in (self.load_settings_btn, self.save_settings_btn, self.save_settings_as_btn):
            btn.setFixedHeight(27)
            settings_actions.addWidget(btn, stretch=1)
        profile_layout.addLayout(settings_actions)

        json_actions = QtWidgets.QHBoxLayout()
        json_actions.setContentsMargins(0, 0, 0, 0)
        json_actions.setSpacing(5)
        self.export_settings_json_btn = QtWidgets.QPushButton("Export JSON")
        self.import_settings_json_btn = QtWidgets.QPushButton("Import JSON")
        for btn in (self.export_settings_json_btn, self.import_settings_json_btn):
            btn.setFixedHeight(27)
            json_actions.addWidget(btn, stretch=1)
        profile_layout.addLayout(json_actions)

        profile_layout.addWidget(self._make_divider())
        profile_layout.addWidget(self._make_eyebrow("LOADED PROFILE METADATA"))

        self.settings_status = QtWidgets.QLabel()
        self.settings_status.setObjectName("profileBadge")
        self.settings_status.setWordWrap(True)
        self.settings_ids_status = QtWidgets.QLabel()
        self.settings_ids_status.setObjectName("profileBadge")
        self.settings_ids_status.setWordWrap(True)
        self.settings_motion_status = QtWidgets.QLabel()
        self.settings_motion_status.setObjectName("profileBadge")
        self.settings_motion_status.setWordWrap(True)
        self._profile_limits_note = QtWidgets.QLabel(self._stage_limit_instructions())
        self._profile_limits_note.setObjectName("tableHint")
        self._profile_limits_note.setWordWrap(True)
        profile_layout.addWidget(self.settings_status)
        profile_layout.addWidget(self.settings_ids_status)
        profile_layout.addWidget(self.settings_motion_status)
        profile_layout.addWidget(self._profile_limits_note)
        profile_layout.addStretch(1)
        self._right_tabs.addTab(profile_scroll, "Profile (INI / JSON)")

        right.addWidget(self._right_tabs, stretch=1)

        shell.addWidget(left_scroll)
        shell.addWidget(center_host, stretch=1)
        shell.addWidget(right_host)

        self.refresh_ports_btn.clicked.connect(self._refresh_port_boxes)
        self.load_settings_btn.clicked.connect(self._load_settings_file)
        self.browse_settings_btn.clicked.connect(self._browse_settings_file)
        self.save_settings_btn.clicked.connect(self._save_settings_file)
        self.save_settings_as_btn.clicked.connect(self._save_settings_file_as)
        self.export_settings_json_btn.clicked.connect(self._export_settings_json)
        self.import_settings_json_btn.clicked.connect(self._import_settings_json)
        self.read_status_btn.clicked.connect(self._poll_stage_state)
        self.read_position_btn.clicked.connect(self._read_current_position)
        self.goto_btn.clicked.connect(self._move_to_selected_hole)
        self.home_top_btn.clicked.connect(self._home_top)
        self.home_center_btn.clicked.connect(self._home_xy_center)
        self.corner_btn.clicked.connect(self._move_xy_corner)
        self.refresh_live_btn.clicked.connect(self._poll_stage_state)
        self.capture_btn.clicked.connect(self._capture_calibration)
        self.clear_calibration_btn.clicked.connect(self._clear_calibration)
        self.target_hole.valueChanged.connect(self._sync_selected_hole)
        self.cup_table.itemChanged.connect(self._on_cup_table_item_changed)
        self.cup_table.currentCellChanged.connect(self._on_cup_table_current_cell_changed)
        self.stage_scene.holeSelected.connect(self._on_scene_hole_selected)
        self.stage_scene.holeActivated.connect(self._on_scene_hole_activated)
        self.stage_scene.specialTargetSelected.connect(self._on_scene_special_selected)
        self.stage_scene.specialTargetActivated.connect(self._on_scene_special_activated)
        self.model_x_minus_btn.clicked.connect(lambda: self._jog_axis("x", -self.model_step.value(), self._model_speed("x")))
        self.model_x_plus_btn.clicked.connect(lambda: self._jog_axis("x", self.model_step.value(), self._model_speed("x")))
        self.model_y_minus_btn.clicked.connect(lambda: self._jog_axis("y", -self.model_step.value(), self._model_speed("y")))
        self.model_y_plus_btn.clicked.connect(lambda: self._jog_axis("y", self.model_step.value(), self._model_speed("y")))
        self.model_z_minus_btn.clicked.connect(lambda: self._jog_axis("updown", -self.model_step.value(), self._model_speed("updown")))
        self.model_z_plus_btn.clicked.connect(lambda: self._jog_axis("updown", self.model_step.value(), self._model_speed("updown")))
        self.model_home_xy_btn.clicked.connect(self._home_xy_center)
        self.model_home_z_btn.clicked.connect(self._home_top)
        self.model_xy_speed.valueChanged.connect(lambda value: self._confirm_speed_if_needed("xy", int(value)))
        self.model_z_speed.valueChanged.connect(lambda value: self._confirm_speed_if_needed("updown", int(value)))
        self.disable_updown_check.toggled.connect(self._on_disable_updown_toggled)

    def _configure_accessibility(self) -> None:
        self.target_hole.setAccessibleName(f"Active target cup ({self.SLOT_MIN} to {self.SLOT_MAX})")
        self.goto_btn.setAccessibleName("Move stage to selected cup")
        self.home_top_btn.setAccessibleName("Home Z axis to top limit")
        self.home_center_btn.setAccessibleName("Home XY stage to center reference")
        self.corner_btn.setAccessibleName("Move XY stage to loading corner")
        self.refresh_live_btn.setAccessibleName("Refresh live stage position and switch states")
        self.refresh_ports_btn.setAccessibleName("Refresh available serial COM ports")
        self.read_status_btn.setAccessibleName("Read limit switch states")
        self.read_position_btn.setAccessibleName("Read current X, Y, Z positions")
        self.disable_updown_check.setAccessibleName("Disable up/down axis for XY-only mode")
        self.x_pos_label.setAccessibleName("X position in counts")
        self.y_pos_label.setAccessibleName("Y position in counts")
        self.z_pos_label.setAccessibleName("Z position in counts")
        self.current_hole_label.setAccessibleName("Nearest calibrated tray cup")
        self.position_source_label.setAccessibleName("Stage position telemetry source")
        self.stage_status.setAccessibleName("Stage model status message")
        self.model_xy_speed.setAccessibleName("XY manual velocity in raw counts per second")
        self.model_z_speed.setAccessibleName("Z manual velocity in raw counts per second")
        self.model_step.setAccessibleName("Relative jog step in counts")
        self.model_help_btn.setAccessibleName("Stage controls and VB6 motion limits help")
        self.model_x_minus_btn.setAccessibleName("Jog X axis negative")
        self.model_x_plus_btn.setAccessibleName("Jog X axis positive")
        self.model_y_minus_btn.setAccessibleName("Jog Y axis negative")
        self.model_y_plus_btn.setAccessibleName("Jog Y axis positive")
        self.model_z_minus_btn.setAccessibleName("Jog Z axis negative")
        self.model_z_plus_btn.setAccessibleName("Jog Z axis positive")
        self.model_home_xy_btn.setAccessibleName("Home XY stage to center from jog panel")
        self.model_home_z_btn.setAccessibleName("Home Z axis to top from jog panel")
        self.capture_btn.setAccessibleName("Capture current XY counts for selected cup")
        self.clear_calibration_btn.setAccessibleName("Clear calibration for selected cup")
        self.cup_table.setAccessibleName("Cup position calibration table in counts")
        self.settings_path_edit.setAccessibleName("Loaded VB6 INI or JSON settings file path")
        self.browse_settings_btn.setAccessibleName("Browse for changer settings file")
        self.load_settings_btn.setAccessibleName("Reload settings file")
        self.save_settings_btn.setAccessibleName("Save changer settings to INI file")
        self.save_settings_as_btn.setAccessibleName("Save changer settings to a new INI file")
        self.export_settings_json_btn.setAccessibleName("Export changer settings as JSON")
        self.import_settings_json_btn.setAccessibleName("Import changer settings from JSON")
        self.console.setAccessibleName("Changer XY activity log console")
        for key, label in self._switch_labels.items():
            label.setAccessibleName(f"{key.replace('_', ' ').upper()} limit switch state")

    def _available_ports(self) -> list[str]:
        ports = sorted(port.device for port in list_ports.comports())
        return ports or [""]

    def _set_combo_value(self, combo: QtWidgets.QComboBox, value: str) -> None:
        current = combo.currentText()
        items = [combo.itemText(index) for index in range(combo.count())]
        if value and value not in items:
            combo.addItem(value)
        combo.setCurrentText(value or current)

    def _refresh_port_boxes(self) -> None:
        ports = self._available_ports()
        for combo in self._port_boxes.values():
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItems(ports)
            combo.setCurrentText(current)
            combo.blockSignals(False)

    def _load_config_into_widgets(self) -> None:
        self._refresh_port_boxes()
        self._set_combo_value(self._port_boxes["x"], self.config.x_port)
        self._set_combo_value(self._port_boxes["y"], self.config.y_port)
        self._set_combo_value(self._port_boxes["updown"], self.config.updown_port)
        self._set_combo_value(self._port_boxes["sensor"], self.config.sensor_port)
        self.disable_updown_check.blockSignals(True)
        self.disable_updown_check.setChecked(self.config.updown_disabled)
        self.disable_updown_check.blockSignals(False)
        self.settings_path_edit.setText(str(self.settings_profile.path))
        self.target_hole.setValue(self.config.selected_hole)
        self._apply_settings_profile(self.settings_profile)
        self._update_stage_calibrations()
        self._apply_updown_mode()
        self.stage_scene.set_target_hole(self.config.selected_hole)
        self._sync_cup_table_selection(self.config.selected_hole)

    def _model_speed(self, axis: str) -> int:
        if axis == "updown":
            return int(self.model_z_speed.value())
        return int(self.model_xy_speed.value())

    def _append(self, message: str) -> None:
        self.console.appendPlainText(message)

    def _connect_port(self, key: str) -> None:
        if key == "updown" and self._xy_only_mode_enabled():
            QtWidgets.QMessageBox.information(
                self,
                "Up/Down Disabled",
                "XY-only mode is active. Re-enable up/down before connecting or using the Z axis.",
            )
            self._set_port_toggle_state(key, False)
            return
        port = self._port_boxes[key].currentText().strip()

        def connect():
            if key == "sensor":
                self.controller.connect_sensor(port)
            else:
                result = self._lifecycle.prepare_output()
                if not result.ok:
                    return result
                self.controller.connect_axis(key, port)
            return SafeStateResult(True, "none", f"Connected {key.upper()} on {port}.")

        if key != "sensor" and not self._settings_available:
            self.statusBar().showMessage("Load the station settings before connecting a motor.")
            self._poll_stage_state()
            return
        self._run_safety(connect, after=self._save_config)

    def _disconnect_port(self, key: str, *, after=None) -> None:
        def disconnect():
            if key == "sensor":
                self.controller.disconnect_sensor()
                return SafeStateResult(True, "none", "Disconnected switch monitor.")
            result = self._lifecycle.disconnect((key,))
            if not result.ok:
                return result
            return SafeStateResult(True, "none", f"Disconnected {key.upper()} after verifying it stopped.")

        self._run_safety(disconnect, after=after or self._save_config)

    def _busy(self):
        return self._safety_busy or self._command_thread is not None or self._closeout.closing

    def _pause_controls(self):
        self._workspace.setEnabled(False)
        self._safety_banner.recover_button.setEnabled(False)
        self._poll_timer.stop()

    def _resume_controls(self):
        if not self._busy():
            self._workspace.setEnabled(self._safety_ready)
            self._safety_banner.recover_button.setEnabled(True)
            self._poll_timer.start()
            self._poll_stage_state()

    def _stop_workers(self):
        self._pause_controls()
        if self._command_thread is not None:
            self._command_thread.cancel.set()
        return not (self._safety_busy or self._command_thread is not None)

    @QtCore.Slot(str)
    def _close_cancelled(self, message):
        self.statusBar().showMessage(message)
        self._append(message)
        self._resume_controls()

    def _run_safety(self, operation, *, after=None):
        if self._busy():
            return
        self._safety_busy = True
        self._pause_controls()
        self._after_safety = after
        self._safety_runner.start(operation)

    @QtCore.Slot(object)
    def _safety_finished(self, result):
        self._safety_busy = False
        self._safety_ready = getattr(result, "kind", None) != "live"
        if not isinstance(result, Exception) and result.ok and self._after_safety is not None:
            self._after_safety()
        self._show_safety(result)
        self._resume_controls()

    def _show_safety(self, result):
        result = self.controller.motors.status_for_display(result)
        self._safety_banner.show_status(result)
        self.statusBar().showMessage(result.message)
        self._append(result.message)

    def _run_command(self, label, operation, after):
        if not self._safety_ready or self._busy():
            return
        self._pause_controls()
        self._command_label = label
        self._after_command = after
        self.statusBar().showMessage(f"{label} started.")

        def run(cancel):
            if cancel.is_set():
                raise HardwareError("Motor command cancelled.")
            result = self._lifecycle.prepare_output()
            return operation(cancel) if result.ok else result

        thread = MotorCommandThread(run, self)
        thread.succeeded.connect(self._command_succeeded)
        thread.failed.connect(self._command_failed)
        thread.finished.connect(self._command_finished)
        self._command_thread = thread
        thread.start()

    @QtCore.Slot(object)
    def _command_succeeded(self, result):
        if isinstance(result, SafeStateResult):
            self._show_safety(result)
        elif not self._closeout.closing:
            motors = self.controller.motors
            self._safety_banner.show_status(describe_pending(motors.app_id, motors.store))
            self.statusBar().showMessage(f"{self._command_label} finished. Motors verified stopped.")
            self._after_command(result)

    @QtCore.Slot(str)
    def _command_failed(self, message):
        motors = self.controller.motors
        pending = describe_pending(motors.app_id, motors.store)
        self._safety_banner.show_status(pending)
        detail = pending.message if pending.kind == "foreign" else message
        message = f"{self._command_label} failed: {detail}"
        self.statusBar().showMessage(message)
        self._append(message)

    @QtCore.Slot()
    def _command_finished(self):
        self._command_thread.deleteLater()
        self._command_thread = None
        self._resume_controls()

    def _sync_selected_hole(self, value: int) -> None:
        self.stage_scene.set_target_hole(value)
        self._sync_cup_table_selection(value)
        self._save_config()

    def _calibration_map(self) -> dict[int, tuple[int, int]]:
        mapping: dict[int, tuple[int, int]] = {}
        for item in self.config.calibrations:
            if item.x is not None and item.y is not None:
                mapping[item.hole] = (int(item.x), int(item.y))
        return mapping

    def _set_calibration(self, hole: int, x_pos: int, y_pos: int) -> None:
        updated = False
        for item in self.config.calibrations:
            if item.hole == hole:
                item.x = x_pos
                item.y = y_pos
                updated = True
                break
        if not updated:
            self.config.calibrations.append(HoleCalibration(hole=hole, x=x_pos, y=y_pos))
        self._update_stage_calibrations()
        self._save_config()

    def _clear_calibration(self) -> None:
        hole = self.target_hole.value()
        self.config.calibrations = [item for item in self.config.calibrations if item.hole != hole]
        self._append(f"Cleared cup {hole} calibration.")
        self._update_stage_calibrations()
        self._save_config()

    def _update_stage_calibrations(self) -> None:
        mapping = self._calibration_map()
        self.stage_scene.set_calibrations(mapping)
        self.calibration_summary.setText(f"{len(mapping)} calibrated cups")
        _set_widget_status(self.calibration_summary, "ready" if mapping else "neutral")
        self.cup_table_summary.setText(
            f"{len(mapping)} cups stored. Double-click X or Y to edit counts; blank both cells to clear a cup."
        )
        self._refresh_cup_table()
        self.statusBar().showMessage(f"Profile: {self.settings_profile.path.name} ({len(mapping)} calibrated cups)")

    def _refresh_cup_table(self) -> None:
        blocker = QtCore.QSignalBlocker(self.cup_table)
        del blocker
        mapping = self._calibration_map()
        self.cup_table.blockSignals(True)
        try:
            for row, hole in enumerate(range(self.SLOT_MIN, self.SLOT_MAX + 1)):
                cup_item = self.cup_table.item(row, 0)
                if cup_item is None:
                    cup_item = QtWidgets.QTableWidgetItem()
                    cup_item.setFlags(QtCore.Qt.ItemIsSelectable | QtCore.Qt.ItemIsEnabled)
                    cup_item.setTextAlignment(QtCore.Qt.AlignCenter)
                    self.cup_table.setItem(row, 0, cup_item)
                cup_item.setText(str(hole))

                x_item = self.cup_table.item(row, 1)
                if x_item is None:
                    x_item = QtWidgets.QTableWidgetItem()
                    x_item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                    self.cup_table.setItem(row, 1, x_item)

                y_item = self.cup_table.item(row, 2)
                if y_item is None:
                    y_item = QtWidgets.QTableWidgetItem()
                    y_item.setTextAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                    self.cup_table.setItem(row, 2, y_item)

                if hole in mapping:
                    x_val, y_val = mapping[hole]
                    x_item.setText(str(x_val))
                    y_item.setText(str(y_val))
                else:
                    x_item.setText("")
                    y_item.setText("")
            self._sync_cup_table_selection(self.target_hole.value())
        finally:
            self.cup_table.blockSignals(False)

    def _sync_cup_table_selection(self, hole: int) -> None:
        if not hasattr(self, "cup_table"):
            return
        row = max(0, min(self.SLOT_MAX - self.SLOT_MIN, hole - self.SLOT_MIN))
        self.cup_table.blockSignals(True)
        try:
            self.cup_table.setCurrentCell(row, 0)
            self.cup_table.selectRow(row)
        finally:
            self.cup_table.blockSignals(False)

    def _on_cup_table_current_cell_changed(self, current_row: int, current_column: int, previous_row: int, previous_column: int) -> None:
        del current_column, previous_row, previous_column
        if current_row < 0:
            return
        hole = self.SLOT_MIN + current_row
        if self.target_hole.value() != hole:
            self.target_hole.setValue(hole)

    def _on_cup_table_item_changed(self, item: QtWidgets.QTableWidgetItem) -> None:
        if item.column() not in (1, 2):
            return
        row = item.row()
        hole = self.SLOT_MIN + row
        x_item = self.cup_table.item(row, 1)
        y_item = self.cup_table.item(row, 2)
        x_text = "" if x_item is None else x_item.text().strip()
        y_text = "" if y_item is None else y_item.text().strip()

        if not x_text and not y_text:
            self.config.calibrations = [entry for entry in self.config.calibrations if entry.hole != hole]
            self.stage_status.setText(f"Cleared cup {hole} from the cup-position sheet.")
            self._update_stage_calibrations()
            self._save_config()
            return

        if not x_text or not y_text:
            self.stage_status.setText(f"Cup {hole} needs both X and Y counts before it can be saved.")
            return

        try:
            x_pos = int(x_text)
            y_pos = int(y_text)
        except ValueError:
            self.stage_status.setText(f"Cup {hole} counts must be whole integers.")
            self._refresh_cup_table()
            return

        self._set_calibration(hole, x_pos, y_pos)
        self.stage_status.setText(f"Saved cup {hole} counts from the cup-position sheet.")

    def _nearest_hole_from_xy(self, x_pos: int | None, y_pos: int | None) -> int | None:
        if x_pos is None or y_pos is None:
            return None
        for hole, (hole_x, hole_y) in self._calibration_map().items():
            if abs(x_pos - hole_x) < self.POSITION_TOLERANCE and abs(y_pos - hole_y) < self.POSITION_TOLERANCE:
                return hole
        return None

    def _poll_stage_state(self) -> None:
        if self._busy():
            return
        for key in ("x", "y", "updown"):
            if key == "updown" and self._xy_only_mode_enabled():
                self._set_port_toggle_state(key, False)
                self._port_status[key].setText("Disabled")
                _set_widget_status(self._port_status[key], "warning")
                continue
            connected = self.controller.axis_connected(key)
            self._set_port_toggle_state(key, connected)
            self._port_status[key].setText(f"On {self.controller.axis_port(key)}" if connected else "Off")
            _set_widget_status(self._port_status[key], "ready" if connected else "neutral")
        self._set_port_toggle_state("sensor", self.controller.sensor_connected)
        sensor_connected = self.controller.sensor_connected
        self._port_status["sensor"].setText(f"On {self.controller.sensor_port}" if sensor_connected else "Off")
        _set_widget_status(self._port_status["sensor"], "ready" if sensor_connected else "neutral")
        self._update_header_status()
        try:
            x_pos, y_pos = self.controller.read_xy_position()
            switches = self.controller.reference_switch_states()
            z_pos = self.controller.read_axis_position("updown") if self.controller.axis_connected("updown") and not self._xy_only_mode_enabled() else None
            if self._xy_only_mode_enabled():
                switches["z_top"] = None
        except Exception as exc:
            x_pos, y_pos = None, None
            z_pos = None
            switches = {"z_top": None, "x_load": None, "x_center": None, "y_load": None, "y_center": None}
            message = str(exc)
            if message and message != self._last_poll_error:
                self._last_poll_error = message
                self._append(f"Polling warning: {message}")
        else:
            self._last_poll_error = ""

        if x_pos is not None or y_pos is not None:
            self._record_switch_anchor_positions(x_pos, y_pos, switches)
            if x_pos is not None:
                self._last_live_positions["x"] = x_pos
            if y_pos is not None:
                self._last_live_positions["y"] = y_pos
            if z_pos is not None:
                self._last_live_positions["updown"] = z_pos
            self._position_source = "live read"
        else:
            x_pos, y_pos, source = self._infer_xy_from_switches(switches)
            if z_pos is None and not self._xy_only_mode_enabled():
                z_pos = self._last_live_positions["updown"]
            self._position_source = source if x_pos is not None or y_pos is not None else "unknown"

        self.x_pos_label.setText("--" if x_pos is None else str(x_pos))
        self.y_pos_label.setText("--" if y_pos is None else str(y_pos))
        self.z_pos_label.setText("--" if z_pos is None else str(z_pos))
        self.position_source_label.setText(self._position_source.title())
        _set_widget_status(self.position_source_label, "unavailable" if self._position_source == "unknown" else "neutral")
        current_hole = self._nearest_hole_from_xy(x_pos, y_pos)
        self.current_hole_label.setText("Unknown" if current_hole is None else str(current_hole))
        self.stage_scene.set_current_hole(current_hole)
        self.stage_scene.set_current_xy(x_pos, y_pos)
        self.stage_scene.set_loading_position_active(self._loading_position_active(x_pos, y_pos, switches))
        self._current_stage_hole = current_hole
        self._current_z_pos = z_pos

        for key, label in self._switch_labels.items():
            if key == "z_top" and self._xy_only_mode_enabled():
                label.setText("Disabled")
                _set_widget_status(label, "warning")
                continue
            state = switches.get(key)
            if state is None:
                label.setText("Unknown")
                _set_widget_status(label, "unavailable")
            else:
                label.setText("TRIPPED" if state else "Released")
                _set_widget_status(label, ("ready" if key == "z_top" else "active") if state else "neutral")

    def _home_top(self) -> None:
        if self._xy_only_mode_enabled():
            QtWidgets.QMessageBox.information(self, "Up/Down Disabled", "XY-only mode is active. Re-enable up/down before using Z homing.")
            return
        def finished(result):
            self._last_live_positions["updown"] = result.final_position
            self._append(f"HomeToTop complete: z={result.final_position}, success={result.success}.")

        self._run_command("Home Z", lambda cancel: self.controller.home_to_top(cancel=cancel), finished)

    def _confirm_xy_motion_without_z(self, action: str) -> bool:
        if self._xy_only_mode_enabled():
            return True
        if self.controller.axis_connected("updown"):
            return True
        response = QtWidgets.QMessageBox.question(
            self,
            "Proceed Without Z Axis?",
            "Z axis motor is not connected.\n\n"
            f"Before continuing with {action}, confirm that this test is intentionally running without a Z motor connected and that the sample holder rod is raised clear above the XY stage.\n\n"
            "Continue with XY motion?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if response != QtWidgets.QMessageBox.StandardButton.Yes:
            return False
        self._append(f"Proceeding with {action} without Z axis connection after operator confirmation.")
        return True

    def _home_xy_center(self) -> None:
        allow_without_updown = not self.controller.axis_connected("updown")
        if allow_without_updown and not self._confirm_xy_motion_without_z("Home XY"):
            return
        def finished(results):
            x_res, y_res = results
            self._append(
                "HomeToCenter complete: "
                f"x={x_res.final_position}, y={y_res.final_position}, success={x_res.success and y_res.success}."
            )
            self._last_live_positions["x"] = x_res.final_position
            self._last_live_positions["y"] = y_res.final_position

        self._run_command(
            "Home XY",
            lambda cancel: self.controller.home_xy_to_center(allow_without_updown=allow_without_updown, cancel=cancel),
            finished,
        )

    def _move_xy_corner(self) -> None:
        allow_without_updown = not self.controller.axis_connected("updown")
        if allow_without_updown and not self._confirm_xy_motion_without_z("Move To Corner"):
            return
        def finished(results):
            x_res, y_res = results
            self._last_live_positions["x"] = x_res.final_position
            self._last_live_positions["y"] = y_res.final_position
            self._append(f"MoveToCorner complete: x={x_res.final_position}, y={y_res.final_position}.")

        self._run_command(
            "Move to corner",
            lambda cancel: self.controller.move_xy_to_corner(allow_without_updown=allow_without_updown, cancel=cancel),
            finished,
        )

    def _move_to_selected_hole(self) -> None:
        hole = self.target_hole.value()
        calibration = self._calibration_map().get(hole)
        if calibration is None:
            QtWidgets.QMessageBox.warning(
                self,
                "Uncalibrated Cup",
                f"Cup {hole} does not have a stored X/Y calibration yet. Capture the current position first.",
            )
            return
        allow_without_updown = not self.controller.axis_connected("updown")
        if allow_without_updown and not self._confirm_xy_motion_without_z(f"Move To Cup {hole}"):
            return
        def finished(results):
            x_res, y_res = results
            self._append(
                f"Moved to cup {hole}: x_target={x_res.target}, x_final={x_res.final_position}, "
                f"y_target={y_res.target}, y_final={y_res.final_position}."
            )
            self._last_live_positions["x"] = x_res.final_position
            self._last_live_positions["y"] = y_res.final_position
            self.stage_status.setText(f"Cup {hole} is the active target.")

        self._run_command(
            f"Move to cup {hole}",
            lambda cancel: self.controller.move_xy_absolute(
                *calibration, allow_without_updown=allow_without_updown, cancel=cancel,
            ),
            finished,
        )

    def _capture_calibration(self) -> None:
        try:
            x_pos, y_pos = self.controller.read_xy_position()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Read Position Error", str(exc))
            return
        if x_pos is None or y_pos is None:
            QtWidgets.QMessageBox.warning(self, "Read Position Error", "Connect X and Y before capturing calibration.")
            return
        self._last_live_positions["x"] = x_pos
        self._last_live_positions["y"] = y_pos
        hole = self.target_hole.value()
        self._set_calibration(hole, x_pos, y_pos)
        self._append(f"Captured cup {hole} calibration: x={x_pos}, y={y_pos}.")
        self.stage_status.setText(f"Cup {hole} calibration updated from the live stage position.")
        self._poll_stage_state()

    def _select_scene_hole(self, hole: int) -> str:
        self.target_hole.setValue(hole)
        return "measurement drop-off" if hole == StageScene.CENTER_DROP_HOLE else f"cup {hole}"

    def _on_scene_hole_selected(self, hole: int) -> None:
        label = self._select_scene_hole(hole)
        self.stage_status.setText(f"Selected {label}. Double-click to move there.")

    def _on_scene_hole_activated(self, hole: int) -> None:
        label = self._select_scene_hole(hole)
        self.stage_status.setText(f"Moving to {label}.")
        self._move_to_selected_hole()

    def _on_scene_special_selected(self, target: str) -> None:
        self.stage_scene.set_special_target(target)
        if target == StageScene.LOAD_TARGET:
            self.stage_status.setText("Selected loading position. Double-click LOAD to move to the loading corner.")
            return
        self.stage_status.setText("Selected center reference. Double-click the center hole to home XY to center.")

    def _on_scene_special_activated(self, target: str) -> None:
        self.stage_scene.set_special_target(target)
        if target == StageScene.LOAD_TARGET:
            self.stage_status.setText("Moving to loading position.")
            self._move_xy_corner()
            return
        self.stage_status.setText("Homing XY to center.")
        self._home_xy_center()

    def _jog_axis(self, key: str, delta: int, velocity: int | None = None) -> None:
        if key == "updown" and self._xy_only_mode_enabled():
            QtWidgets.QMessageBox.information(self, "Up/Down Disabled", "XY-only mode is active. Re-enable up/down before jogging Z.")
            return
        def finished(result):
            self._last_live_positions[key] = result.final_position
            self._append(f"Jogged {key.upper()} by {delta}: final={result.final_position}.")

        xy_only = self._xy_only_mode_enabled()
        self._run_command(
            f"Jog {key.upper()}",
            lambda cancel: self.controller.move_axis_relative(
                key, delta, velocity=velocity, allow_without_updown=xy_only, cancel=cancel),
            finished,
        )

    def _render_overlay_payload(self) -> str:
        target = self.target_hole.value()
        current = self._current_stage_hole
        target_text = "Cup 46 / measurement drop-off" if target == StageScene.CENTER_DROP_HOLE else f"Cup {target}"
        if current is None:
            current_text = "Unknown"
        elif current == StageScene.CENTER_DROP_HOLE:
            current_text = "Cup 46 / measurement drop-off"
        else:
            current_text = f"Cup {current}"
        return (
            "Stage overlay: "
            f"target={target_text}; current={current_text}; calibrated={len(self._calibration_map())} cups"
        )

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        if not self._startup_started:
            self._startup_started = True
            QtCore.QTimer.singleShot(0, lambda: self._run_safety(self._lifecycle.startup))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self._closeout.handle_close(event)
        if event.isAccepted():
            try:
                self._save_config()
            except OSError as exc:
                self._append(f"Could not save changer settings. {exc}")


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    set_app_icon(app, "changer_xy_control_icon.png", assets_dir)
    window = MainWindow()
    set_app_icon(window, "changer_xy_control_icon.png", assets_dir)
    window.show()
    return app.exec()
