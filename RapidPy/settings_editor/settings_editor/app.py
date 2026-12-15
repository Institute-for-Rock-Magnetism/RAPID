from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys

from PySide6 import QtCore, QtGui, QtWidgets


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.af_relay_settings import RELAY_MASK_KEYS, LEGACY_RELAY_KEYS, relay_migration_settings  # noqa: E402
from rapidpy_common.af_relay_widget import RelayWiringSummary  # noqa: E402
from rapidpy_common.paths import station_data_directory  # noqa: E402
from rapidpy_common.safety_ui import SafetyBanner  # noqa: E402
from rapidpy_common.startup_closeout import APPS, describe_pending  # noqa: E402
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
)
from rapidpy_common.ui import (  # noqa: E402
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
    workspace_window_size,
)


DEFAULT_INI_PATH = (station_data_directory("VB6") if getattr(sys, "frozen", False)
                    else Path(__file__).resolve().parents[3] / "VB6") / "Defaults.ini"
_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_ICON_NAME = "settings_editor_icon.png"

_STATUS_PREFIXES: dict[str, str] = {
    "neutral": "STATUS",
    "ready": "READY",
    "active": "ACTIVE",
    "warning": "WARNING",
    "error": "ERROR",
    "unavailable": "UNAVAILABLE",
    "simulated": "SIMULATED",
}


def _set_semantic_chip(
    label: QtWidgets.QLabel,
    text: str,
    level: str = "neutral",
    *,
    accessible_name: str | None = None,
    show_prefix: bool = True,
) -> None:
    """Apply a stylesheet-driven semantic status state with an explicit text prefix."""
    normalized = str(level).strip().lower()
    if normalized not in _STATUS_PREFIXES:
        normalized = "neutral"
    prefix = _STATUS_PREFIXES[normalized]
    message = (str(text).strip() or "No status available") if show_prefix else text
    visible = (
        message
        if (not show_prefix or message.upper().startswith(f"{prefix} —") or message.upper().startswith(f"{prefix}:"))
        else f"{prefix} — {message}"
    )
    label.setProperty("status", normalized)
    label.setText(visible)
    if accessible_name:
        label.setAccessibleName(accessible_name)
    label.setAccessibleDescription(f"{prefix.title()} state. {message}")
    style = label.style()
    style.unpolish(label)
    style.polish(label)
    label.update()


def _repolish(widget: QtWidgets.QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


SETTINGS_EDITOR_QSS = f"""
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.92), stop:1 rgba(255, 250, 248, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#brandMark {{
    background: transparent;
    border: none;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 252, 250, 0.72));
    border: 1px solid rgba(255, 255, 255, 0.95);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 15px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 249, 246, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-radius: 15px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#commandBar {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 250, 247, 0.74));
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 13px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#toolbarDivider {{
    background: rgba(122, 2, 25, 0.16);
    min-width: 1px;
    max-width: 1px;
    margin: 4px 4px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#toolbarGroupLabel {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
    padding-right: 2px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#metricTile {{
    background: rgba(255, 255, 255, 0.80);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-left: 3.5px solid rgba(122, 2, 25, 0.35);
    border-radius: 10px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#metricTile[accent="maroon"] {{
    border-left: 3.5px solid {GLASS.maroon};
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#metricTile[accent="gold"] {{
    border-left: 3.5px solid #c98a00;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#metricTile[accent="teal"] {{
    border-left: 3.5px solid {GLASS.teal};
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#metricTile[accent="ready"] {{
    border-left: 3.5px solid #15803d;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QFrame#metricTile[accent="warning"] {{
    border-left: 3.5px solid #b45309;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#metricKey {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 740;
    letter-spacing: 0.7px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#pathPill {{
    color: #261E21;
    background: transparent;
    border: none;
    padding: 0px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 12px;
    font-weight: 700;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#valuePill {{
    color: #261E21;
    background: transparent;
    border: none;
    padding: 0px;
    font-size: 14px;
    font-weight: 760;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#metricSub {{
    color: {GLASS.muted};
    font-size: 10px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 14px;
    font-weight: 760;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#sectionTitle {{
    color: {GLASS.maroon_dark};
    font-size: 16.5px;
    font-weight: 780;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#subtitle,
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#metaPill {{
    background: rgba(122, 2, 25, 0.08);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 9px;
    padding: 3px 10px;
    color: {GLASS.maroon_dark};
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#emptyHint {{
    color: #5c4b4e;
    background: rgba(255, 251, 244, 0.82);
    border: 1px solid rgba(180, 120, 10, 0.24);
    border-left: 3px solid {GLASS.gold};
    border-radius: 9px;
    padding: 6px 9px;
    font-size: 10.5px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#statusChip {{
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 9px;
    padding: 4px 10px;
    color: #3f3235;
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.45);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.92);
    border-color: rgba(202, 138, 4, 0.50);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.48);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#statusChip[status="error"],
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.50);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.48);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton {{
    min-height: 22px;
    padding: 5px 11px;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 620;
    color: #261E21;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.96), stop:1 rgba(250, 245, 242, 0.84));
    border: 1px solid rgba(122, 2, 25, 0.28);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton:hover {{
    background: rgba(255, 255, 255, 1.0);
    border-color: rgba(122, 2, 25, 0.56);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: rgba(56, 46, 48, 0.44);
    background: rgba(255, 255, 255, 0.42);
    border: 1px dashed rgba(122, 2, 25, 0.22);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    font-weight: 720;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.82);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 0.72);
    background: rgba(122, 2, 25, 0.36);
    border: 1px solid rgba(122, 2, 25, 0.26);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton#dangerSubtle:enabled {{
    color: #88131d;
    background: rgba(254, 242, 242, 0.86);
    border: 1px solid rgba(185, 28, 28, 0.34);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPushButton#dangerSubtle:hover:enabled {{
    background: rgba(254, 226, 226, 0.96);
    border-color: rgba(185, 28, 28, 0.62);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLineEdit {{
    min-height: 22px;
    padding: 5px 9px;
    border-radius: 9px;
    background: rgba(255, 255, 255, 0.94);
    border: 1px solid rgba(122, 2, 25, 0.26);
    color: #261E21;
    font-size: 11px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QLineEdit:focus {{
    border: 2px solid {GLASS.maroon};
    background: #ffffff;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QListWidget {{
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 11px;
    padding: 4px;
    outline: none;
    font-size: 11.5px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QListWidget:focus {{
    border: 1.5px solid {GLASS.maroon};
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QListWidget::item {{
    padding: 6px 10px;
    margin: 1px 0px;
    border-radius: 7px;
    color: #261E21;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QListWidget::item:hover {{
    background: rgba(122, 2, 25, 0.08);
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QListWidget::item:selected {{
    background: rgba(122, 2, 25, 0.14);
    color: {GLASS.maroon_dark};
    font-weight: 700;
    border-left: 3px solid {GLASS.maroon};
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QWidget#relayWiringSummary {{
    background: rgba(255, 253, 250, 0.78);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-left: 3.5px solid {GLASS.maroon};
    border-radius: 11px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable {{
    background: rgba(255, 255, 255, 0.96);
    alternate-background-color: rgba(250, 245, 241, 0.90);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 10px;
    padding: 0px;
    gridline-color: rgba(122, 2, 25, 0.10);
    selection-background-color: rgba(122, 2, 25, 0.11);
    selection-color: #261E21;
    font-size: 11.5px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable:focus {{
    border: 1.5px solid {GLASS.maroon};
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable::item {{
    padding: 4px 12px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable QHeaderView {{
    background: transparent;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable QHeaderView::section {{
    background: #f5ece8;
    border: none;
    border-right: 1px solid rgba(122, 2, 25, 0.12);
    border-bottom: 1.5px solid rgba(122, 2, 25, 0.24);
    border-radius: 0px;
    padding: 6px 12px;
    color: {GLASS.maroon_dark};
    font-size: 11px;
    font-weight: 740;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable QHeaderView::section:first {{
    border-top-left-radius: 9px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable QHeaderView::section:last {{
    border-right: none;
    border-top-right-radius: 9px;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QTableWidget#entryTable QLineEdit {{
    border-radius: 4px;
    padding: 2px 6px;
    border: 1.5px solid {GLASS.maroon};
    background: #ffffff;
}}
QMainWindow#settingsEditorWindow QWidget#glassBackdrop QPlainTextEdit#historyConsole {{
    background: #251a1e;
    color: #fff3d1;
    border-radius: 11px;
    border: 1px solid rgba(253, 181, 21, 0.34);
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#settingsEditorWindow QStatusBar {{
    background: rgba(255, 252, 250, 0.94);
    border-top: 1px solid rgba(122, 2, 25, 0.16);
    color: #4f4144;
    font-size: 11px;
    padding: 2px 12px;
}}
QMainWindow#settingsEditorWindow QStatusBar::item {{
    border: none;
}}
QMainWindow#settingsEditorWindow QStatusBar QLabel#statusHint {{
    color: {GLASS.muted};
    font-size: 10.5px;
    padding-right: 6px;
}}
"""


@dataclass
class IniEntry:
    key: str
    value: str


@dataclass
class IniSection:
    name: str
    entries: list[IniEntry] = field(default_factory=list)


@dataclass
class IniDocument:
    sections: list[IniSection] = field(default_factory=list)


def load_ini_document(path: Path) -> IniDocument:
    sections: list[IniSection] = []
    current: IniSection | None = None
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith((";", "#")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            current = IniSection(name=stripped[1:-1].strip())
            sections.append(current)
            continue
        if current is None or "=" not in raw_line:
            continue
        key, value = raw_line.split("=", 1)
        current.entries.append(IniEntry(key=key.strip(), value=value.strip()))
    return IniDocument(sections=sections)


def save_ini_document(document: IniDocument, path: Path) -> None:
    lines: list[str] = []
    for index, section in enumerate(document.sections):
        if index:
            lines.append("")
        lines.append(f"[{section.name}]")
        for entry in section.entries:
            lines.append(f"{entry.key}={entry.value}")
    payload = "\n".join(lines).rstrip() + "\n"
    path.write_text(payload, encoding="utf-8")


def document_to_json_payload(document: IniDocument) -> dict[str, object]:
    return {
        "sections": [
            {
                "name": section.name,
                "entries": [{"key": entry.key, "value": entry.value} for entry in section.entries],
            }
            for section in document.sections
        ]
    }


def document_from_json_payload(payload: object) -> IniDocument:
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

    sections: list[IniSection] = []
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

        entry_payloads = section_payload.get("entries", [])
        if not isinstance(entry_payloads, list):
            raise ValueError(f"Section {name} has an invalid entries list.")

        entries: list[IniEntry] = []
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
            entries.append(IniEntry(key=key, value="" if value is None else str(value)))
        sections.append(IniSection(name=name, entries=entries))
    return IniDocument(sections=sections)


class MainWindow(QtWidgets.QMainWindow):
    _DEFAULT_WINDOW_SIZE = (1280, 800)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("settingsEditorWindow")
        self.setWindowTitle("RapidPy Settings Editor")
        self.setAccessibleName("RapidPy Settings Editor")
        self.current_path: Path | None = None
        self.document = IniDocument()
        self._dirty = False
        self._updating_sections = False
        self._updating_entries = False
        self._build_ui()
        self._apply_style_overrides()
        self.setMinimumSize(960, 620)
        self.resize(*self._DEFAULT_WINDOW_SIZE)
        if DEFAULT_INI_PATH.exists():
            self._load_document(DEFAULT_INI_PATH)
        else:
            self._set_dirty(False)
            self._refresh_ui()
            self._update_status_bar("STATUS — Ready. Open an INI file or import JSON to begin.")

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        self._show_pending_safety()

    def _show_pending_safety(self) -> None:
        status = describe_pending("settings_editor")
        if status.state is not None:
            owner = status.owner.app_id
            operation = f"{APPS[owner][0]}'s unfinished operation" if owner else "the unfinished operation"
            status = replace(status, message=(
                f"{status.message} Changing wiring or board settings can prevent recovery of "
                f"{operation} until the original settings are restored."
            ))
        self._safety_banner.show_status(status)

    def _fit_to_screen(self, screen: QtGui.QScreen | None = None) -> None:
        target_screen = screen or self.screen() or QtWidgets.QApplication.primaryScreen()
        if target_screen is None:
            return
        area = target_screen.availableGeometry()
        width, height = workspace_window_size(
            area,
            (self.width(), self.height()),
            (min(960, area.width()), min(620, area.height())),
        )
        self.setMinimumSize(min(960, area.width()), min(620, area.height()))
        self.setMaximumSize(area.width(), area.height())
        if self.isMaximized() or self.isFullScreen():
            return
        self.resize(width, height)
        frame = self.frameGeometry()
        new_x = max(area.left(), min(frame.left(), area.right() - frame.width() + 1))
        new_y = max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1))
        self.move(new_x, new_y)

    def _build_metric_tile(
        self,
        eyebrow: str,
        value_widget: QtWidgets.QLabel,
        subtext: str,
        *,
        accent: str = "maroon",
    ) -> tuple[QtWidgets.QFrame, QtWidgets.QLabel]:
        tile = QtWidgets.QFrame()
        tile.setObjectName("metricTile")
        tile.setProperty("accent", accent)
        tile_layout = QtWidgets.QVBoxLayout(tile)
        tile_layout.setContentsMargins(11, 7, 11, 7)
        tile_layout.setSpacing(1)
        key_label = QtWidgets.QLabel(eyebrow)
        key_label.setObjectName("metricKey")
        sub_label = QtWidgets.QLabel(subtext)
        sub_label.setObjectName("metricSub")
        tile_layout.addWidget(key_label)
        tile_layout.addWidget(value_widget)
        tile_layout.addWidget(sub_label)
        apply_glass_shadow(tile, blur=16, offset_y=3, alpha=18)
        return tile, sub_label

    def _build_ui(self) -> None:
        content = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self._safety_banner = SafetyBanner(content)
        self._safety_banner.label.setWordWrap(True)
        layout.addWidget(self._safety_banner)

        self._header = install_glass_shell(
            self,
            content,
            title="Settings Editor",
            subtitle="Edit VB6-compatible RAPID INI files by section, exchange JSON, and restore pre-save snapshots.",
            badge="INI EDITOR",
            margins=12,
        )
        icon = load_app_icon(_ICON_NAME, _ASSETS_DIR)
        if not icon.isNull():
            brand_mark = QtWidgets.QLabel()
            brand_mark.setObjectName("brandMark")
            brand_mark.setPixmap(icon.pixmap(36, 36))
            brand_mark.setFixedSize(36, 36)
            header_layout = self._header.layout()
            if isinstance(header_layout, QtWidgets.QHBoxLayout):
                header_layout.insertWidget(0, brand_mark)
        _set_semantic_chip(
            self._header.status_chip,
            "No INI loaded",
            "neutral",
            accessible_name="Document save state",
        )

        self._relay_wiring = RelayWiringSummary()
        if self._relay_wiring.layout() is not None:
            self._relay_wiring.layout().setContentsMargins(12, 8, 12, 8)
            self._relay_wiring.layout().setSpacing(6)
        layout.addWidget(self._relay_wiring)

        # Top telemetry strip: active file path, document counts, and snapshot count
        summary_row = QtWidgets.QHBoxLayout()
        summary_row.setSpacing(10)

        self.file_path_label = QtWidgets.QLabel("No INI loaded")
        self.file_path_label.setObjectName("pathPill")
        self.file_path_label.setAccessibleName("Active INI file path")
        self.file_path_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.file_path_label.setMinimumWidth(0)
        self._path_tile, self._path_sub_label = self._build_metric_tile(
            "ACTIVE INI FILE",
            self.file_path_label,
            "VB6-compatible configuration source",
            accent="maroon",
        )

        self.summary_label = QtWidgets.QLabel("0 sections, 0 keys")
        self.summary_label.setObjectName("valuePill")
        self.summary_label.setAccessibleName("Document sections and keys count")
        self._summary_tile, self._summary_sub_label = self._build_metric_tile(
            "DOCUMENT SCOPE",
            self.summary_label,
            "Loaded VB6 INI sections & keys",
            accent="teal",
        )

        self.snapshot_label = QtWidgets.QLabel("No snapshots yet")
        self.snapshot_label.setObjectName("valuePill")
        self.snapshot_label.setAccessibleName("Pre-save snapshot count")
        self._snapshot_tile, self._snapshot_sub_label = self._build_metric_tile(
            "PRE-SAVE SNAPSHOTS",
            self.snapshot_label,
            "Captured automatically before saving",
            accent="gold",
        )

        summary_row.addWidget(self._path_tile, stretch=5)
        summary_row.addWidget(self._summary_tile, stretch=2)
        summary_row.addWidget(self._snapshot_tile, stretch=2)
        layout.addLayout(summary_row)

        # Unified document command ribbon grouped by task
        command_bar = QtWidgets.QFrame()
        command_bar.setObjectName("commandBar")
        apply_glass_shadow(command_bar, blur=20, offset_y=4, alpha=22)
        action_row = QtWidgets.QHBoxLayout(command_bar)
        action_row.setContentsMargins(12, 7, 12, 7)
        action_row.setSpacing(7)

        file_group_lbl = QtWidgets.QLabel("FILE")
        file_group_lbl.setObjectName("toolbarGroupLabel")
        self.load_defaults_btn = QtWidgets.QPushButton("Load Defaults.ini")
        self.load_defaults_btn.setAccessibleName("Load VB6 Defaults.ini")
        self.load_defaults_btn.setToolTip(f"Load default INI ({DEFAULT_INI_PATH})")
        self.open_btn = QtWidgets.QPushButton("Open INI")
        self.open_btn.setAccessibleName("Open INI file")
        self.reload_btn = QtWidgets.QPushButton("Reload")
        self.reload_btn.setAccessibleName("Reload current INI file from disk")

        divider_1 = QtWidgets.QFrame()
        divider_1.setObjectName("toolbarDivider")

        save_group_lbl = QtWidgets.QLabel("WRITE")
        save_group_lbl.setObjectName("toolbarGroupLabel")
        self.save_btn = QtWidgets.QPushButton("Save")
        self.save_btn.setObjectName("accent")
        self.save_btn.setAccessibleName("Save active INI file")
        self.save_btn.setToolTip("Snapshot previous INI and write changes to disk")
        self.save_as_btn = QtWidgets.QPushButton("Save As")
        self.save_as_btn.setAccessibleName("Save INI file as")

        divider_2 = QtWidgets.QFrame()
        divider_2.setObjectName("toolbarDivider")

        json_group_lbl = QtWidgets.QLabel("JSON EXCHANGE")
        json_group_lbl.setObjectName("toolbarGroupLabel")
        self.export_json_btn = QtWidgets.QPushButton("Export JSON")
        self.export_json_btn.setAccessibleName("Export settings to JSON")
        self.import_json_btn = QtWidgets.QPushButton("Import JSON")
        self.import_json_btn.setAccessibleName("Import settings from JSON")

        action_row.addWidget(file_group_lbl)
        action_row.addWidget(self.load_defaults_btn)
        action_row.addWidget(self.open_btn)
        action_row.addWidget(self.reload_btn)
        action_row.addWidget(divider_1)
        action_row.addWidget(save_group_lbl)
        action_row.addWidget(self.save_btn)
        action_row.addWidget(self.save_as_btn)
        action_row.addStretch(1)
        action_row.addWidget(divider_2)
        action_row.addWidget(json_group_lbl)
        action_row.addWidget(self.export_json_btn)
        action_row.addWidget(self.import_json_btn)
        layout.addWidget(command_bar)

        # Main 3-column workspace splitter
        self._splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(8)
        workspace_scroll = QtWidgets.QScrollArea()
        workspace_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        workspace_scroll.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        workspace_scroll.setWidgetResizable(True)
        workspace_scroll.viewport().setAutoFillBackground(False)
        workspace_scroll.setWidget(self._splitter)
        layout.addWidget(workspace_scroll, stretch=1)

        # Left column: Sections navigator card
        sections_card, sections_layout = self._build_card(
            "Sections",
            "Browse and filter INI sections.",
            eyebrow="NAVIGATION",
        )
        sections_card.setMinimumWidth(235)
        self._section_count_pill = QtWidgets.QLabel("0 sections")
        self._section_count_pill.setObjectName("metaPill")
        self._section_count_pill.setAccessibleName("Visible section count")
        self._section_count_pill.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed
        )
        self._attach_card_header_widget(sections_layout, self._section_count_pill)

        self.section_search = QtWidgets.QLineEdit()
        self.section_search.setPlaceholderText("Filter sections...")
        self.section_search.setAccessibleName("Filter sections")
        sections_layout.addWidget(self.section_search)

        self.section_list = QtWidgets.QListWidget()
        self.section_list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.section_list.setAccessibleName("INI sections list")
        sections_layout.addWidget(self.section_list, stretch=1)

        section_actions_col = QtWidgets.QVBoxLayout()
        section_actions_col.setSpacing(6)
        self.add_section_btn = QtWidgets.QPushButton("Add Section")
        self.add_section_btn.setAccessibleName("Add new INI section")
        section_actions_col.addWidget(self.add_section_btn)

        section_button_row = QtWidgets.QHBoxLayout()
        section_button_row.setSpacing(6)
        self.rename_section_btn = QtWidgets.QPushButton("Rename")
        self.rename_section_btn.setAccessibleName("Rename selected INI section")
        self.remove_section_btn = QtWidgets.QPushButton("Remove")
        self.remove_section_btn.setObjectName("dangerSubtle")
        self.remove_section_btn.setAccessibleName("Remove selected INI section")
        section_button_row.addWidget(self.rename_section_btn, stretch=1)
        section_button_row.addWidget(self.remove_section_btn, stretch=1)
        section_actions_col.addLayout(section_button_row)
        sections_layout.addLayout(section_actions_col)
        self._splitter.addWidget(sections_card)

        # Center hero column: Active section key/value table
        editor_card = QtWidgets.QFrame()
        editor_card.setObjectName("liveHeroCard")
        editor_card.setMinimumWidth(420)
        editor_layout = QtWidgets.QVBoxLayout(editor_card)
        editor_layout.setContentsMargins(14, 11, 14, 12)
        editor_layout.setSpacing(8)
        apply_glass_shadow(editor_card, blur=26, offset_y=6, alpha=30)

        editor_header_row = QtWidgets.QHBoxLayout()
        editor_header_row.setContentsMargins(0, 0, 0, 0)
        editor_header_row.setSpacing(8)
        editor_title_col = QtWidgets.QVBoxLayout()
        editor_title_col.setContentsMargins(0, 0, 0, 0)
        editor_title_col.setSpacing(1)
        editor_eyebrow = QtWidgets.QLabel("SECTION VALUES")
        editor_eyebrow.setObjectName("sectionEyebrow")
        self.section_title = QtWidgets.QLabel("Select a section")
        self.section_title.setObjectName("sectionTitle")
        self.section_title.setAccessibleName("Active section name")
        editor_title_col.addWidget(editor_eyebrow)
        editor_title_col.addWidget(self.section_title)
        editor_header_row.addLayout(editor_title_col, stretch=1)

        self._section_keys_pill = QtWidgets.QLabel("0 keys")
        self._section_keys_pill.setObjectName("metaPill")
        self._section_keys_pill.setAccessibleName("Keys in active section")
        self._section_keys_pill.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed
        )
        editor_header_row.addWidget(self._section_keys_pill, alignment=QtCore.Qt.AlignmentFlag.AlignVCenter)
        editor_layout.addLayout(editor_header_row)

        self.section_help = QtWidgets.QLabel(
            "Edit keys or values in place (double-click or press F2). Select rows to remove."
        )
        self.section_help.setObjectName("subtitle")
        self.section_help.setWordWrap(True)
        editor_layout.addWidget(self.section_help)

        self.entry_table = QtWidgets.QTableWidget(0, 2)
        self.entry_table.setObjectName("entryTable")
        self.entry_table.setAccessibleName("Section key and value table")
        self.entry_table.setHorizontalHeaderLabels(["Key", "Value"])
        self.entry_table.verticalHeader().setVisible(False)
        self.entry_table.verticalHeader().setDefaultSectionSize(29)
        self.entry_table.setAlternatingRowColors(True)
        self.entry_table.setShowGrid(True)
        self.entry_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.entry_table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.entry_table.setEditTriggers(
            QtWidgets.QAbstractItemView.DoubleClicked
            | QtWidgets.QAbstractItemView.EditKeyPressed
            | QtWidgets.QAbstractItemView.SelectedClicked
        )
        entry_header = self.entry_table.horizontalHeader()
        entry_header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        entry_header.setMinimumSectionSize(195)
        entry_header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        entry_header.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self._mono_font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        self._mono_font.setPointSizeF(9.5)
        editor_layout.addWidget(self.entry_table, stretch=1)

        entry_button_row = QtWidgets.QHBoxLayout()
        entry_button_row.setSpacing(8)
        self.add_entry_btn = QtWidgets.QPushButton("Add Key")
        self.add_entry_btn.setAccessibleName("Add key to active section")
        self.remove_entry_btn = QtWidgets.QPushButton("Remove Selected")
        self.remove_entry_btn.setObjectName("dangerSubtle")
        self.remove_entry_btn.setAccessibleName("Remove selected keys from active section")
        entry_order_hint = QtWidgets.QLabel("Key order preserved on save")
        entry_order_hint.setObjectName("hint")
        entry_button_row.addWidget(self.add_entry_btn)
        entry_button_row.addWidget(self.remove_entry_btn)
        entry_button_row.addStretch(1)
        entry_button_row.addWidget(entry_order_hint)
        editor_layout.addLayout(entry_button_row)
        self._splitter.addWidget(editor_card)

        # Right column: stacked Pre-Save Snapshots card + Activity Log card
        right_column = QtWidgets.QWidget()
        right_column.setMinimumWidth(260)
        right_layout = QtWidgets.QVBoxLayout(right_column)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        history_card, history_layout = self._build_card(
            "Pre-Save Snapshots",
            "Previous INI revisions captured before each save.",
            eyebrow="VERSION HISTORY",
        )
        self._history_count_pill = QtWidgets.QLabel("0 saved")
        self._history_count_pill.setObjectName("metaPill")
        self._history_count_pill.setAccessibleName("Saved snapshot count")
        self._history_count_pill.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed
        )
        self._attach_card_header_widget(history_layout, self._history_count_pill)

        self._history_empty_note = QtWidgets.QLabel(
            "No snapshots yet. Each Save stores a restorable checkpoint in .rapidpy_history/."
        )
        self._history_empty_note.setObjectName("emptyHint")
        self._history_empty_note.setWordWrap(True)
        history_layout.addWidget(self._history_empty_note)

        self.history_list = QtWidgets.QListWidget()
        self.history_list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.history_list.setAccessibleName("Pre-save snapshot history list")
        self.history_list.setMinimumHeight(72)
        history_layout.addWidget(self.history_list, stretch=1)

        history_button_col = QtWidgets.QVBoxLayout()
        history_button_col.setSpacing(6)
        self.restore_snapshot_btn = QtWidgets.QPushButton("Load Snapshot Into Editor")
        self.restore_snapshot_btn.setAccessibleName("Load selected snapshot into editor")
        self.open_history_btn = QtWidgets.QPushButton("Open History Folder")
        self.open_history_btn.setAccessibleName("Open snapshot history folder")
        history_button_col.addWidget(self.restore_snapshot_btn)
        history_button_col.addWidget(self.open_history_btn)
        history_layout.addLayout(history_button_col)
        right_layout.addWidget(history_card, stretch=5)

        log_card, log_layout = self._build_card(
            "Activity Log",
            None,
            eyebrow="SESSION LOG",
        )
        self.status_console = QtWidgets.QPlainTextEdit()
        self.status_console.setReadOnly(True)
        self.status_console.setObjectName("historyConsole")
        self.status_console.setAccessibleName("Settings editor activity log")
        self.status_console.setMinimumHeight(130)
        log_layout.addWidget(self.status_console, stretch=1)
        right_layout.addWidget(log_card, stretch=4)

        self._splitter.addWidget(right_column)
        self._splitter.setStretchFactor(0, 2)
        self._splitter.setStretchFactor(1, 6)
        self._splitter.setStretchFactor(2, 3)
        self._splitter.setSizes([250, 690, 300])

        # Status bar
        status_bar = self.statusBar()
        status_bar.setSizeGripEnabled(False)
        self._status_bar_hint = QtWidgets.QLabel("Double-click or F2 to edit · Pre-save snapshots enabled")
        self._status_bar_hint.setObjectName("statusHint")
        status_bar.addPermanentWidget(self._status_bar_hint)

        self.load_defaults_btn.clicked.connect(self._load_defaults)
        self.open_btn.clicked.connect(self._open_ini)
        self.reload_btn.clicked.connect(self._reload_current_file)
        self.save_btn.clicked.connect(self._save_current_file)
        self.save_as_btn.clicked.connect(self._save_as)
        self.export_json_btn.clicked.connect(self._export_json)
        self.import_json_btn.clicked.connect(self._import_json)
        self.section_search.textChanged.connect(self._refresh_section_list)
        self.section_list.currentRowChanged.connect(self._on_section_selection_changed)
        self.add_section_btn.clicked.connect(self._add_section)
        self.rename_section_btn.clicked.connect(self._rename_section)
        self.remove_section_btn.clicked.connect(self._remove_section)
        self.add_entry_btn.clicked.connect(self._add_entry)
        self.remove_entry_btn.clicked.connect(self._remove_selected_entries)
        self.entry_table.itemChanged.connect(self._on_entry_item_changed)
        self.restore_snapshot_btn.clicked.connect(self._load_selected_snapshot_into_editor)
        self.open_history_btn.clicked.connect(self._open_history_folder)
        self.history_list.itemDoubleClicked.connect(lambda _item: self._load_selected_snapshot_into_editor())

    def _attach_card_header_widget(self, card_layout: QtWidgets.QVBoxLayout, widget: QtWidgets.QWidget) -> None:
        header_item = card_layout.itemAt(0)
        if header_item is not None and isinstance(header_item.layout(), QtWidgets.QHBoxLayout):
            header_item.layout().addWidget(widget, alignment=QtCore.Qt.AlignmentFlag.AlignVCenter)

    def _build_card(
        self,
        title_text: str,
        subtitle_text: str | None = None,
        *,
        eyebrow: str | None = None,
        hero: bool = False,
    ) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
        card = QtWidgets.QFrame()
        card.setObjectName("liveHeroCard" if hero else "card")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(13, 11, 13, 12)
        layout.setSpacing(8)

        header_row = QtWidgets.QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)
        title_col = QtWidgets.QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)
        if eyebrow:
            eyebrow_lbl = QtWidgets.QLabel(eyebrow)
            eyebrow_lbl.setObjectName("sectionEyebrow")
            title_col.addWidget(eyebrow_lbl)
        title = QtWidgets.QLabel(title_text)
        title.setObjectName("cardTitle")
        title_col.addWidget(title)
        header_row.addLayout(title_col, stretch=1)
        layout.addLayout(header_row)

        if subtitle_text:
            subtitle = QtWidgets.QLabel(subtitle_text)
            subtitle.setObjectName("subtitle")
            subtitle.setWordWrap(True)
            layout.addWidget(subtitle)
        apply_glass_shadow(card, blur=26 if hero else 22, offset_y=6 if hero else 5, alpha=30 if hero else 24)
        return card, layout

    def _apply_style_overrides(self) -> None:
        if SETTINGS_EDITOR_QSS not in self.styleSheet():
            self.setStyleSheet(self.styleSheet() + SETTINGS_EDITOR_QSS)

    def _update_status_bar(self, message: str) -> None:
        self.statusBar().showMessage(message)

    def _update_semantic_state(self) -> None:
        if self._dirty:
            _set_semantic_chip(
                self._header.status_chip,
                "Unsaved changes",
                "warning",
                accessible_name="Document save state",
            )
            self._path_tile.setProperty("accent", "warning")
            self._path_sub_label.setText("Modified in editor — click Save to write INI")
        elif self.current_path is not None:
            _set_semantic_chip(
                self._header.status_chip,
                "Saved",
                "ready",
                accessible_name="Document save state",
            )
            self._path_tile.setProperty("accent", "ready")
            self._path_sub_label.setText("Synced with disk · VB6-compatible INI")
        else:
            _set_semantic_chip(
                self._header.status_chip,
                "No INI attached",
                "neutral",
                accessible_name="Document save state",
            )
            self._path_tile.setProperty("accent", "maroon")
            self._path_sub_label.setText("Open an INI file or import JSON")
        _repolish(self._path_tile)

    def _append_status(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.status_console.appendPlainText(f"[{timestamp}] {message}")
        prefix = "WARNING" if self._dirty else ("READY" if self.current_path is not None else "STATUS")
        if "failed" in message.lower():
            prefix = "ERROR"
        self._update_status_bar(f"{prefix} — {message}")

    def _history_dir_for(self, target: Path) -> Path:
        return target.parent / ".rapidpy_history" / target.stem

    def _history_files_for_current_path(self) -> list[Path]:
        if self.current_path is None:
            return []
        history_dir = self._history_dir_for(self.current_path)
        if not history_dir.exists():
            return []
        return sorted(history_dir.glob(f"*{self.current_path.suffix}"), reverse=True)

    def _create_snapshot(self, target: Path) -> Path | None:
        if not target.exists():
            return None
        history_dir = self._history_dir_for(target)
        history_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        suffix = target.suffix or ".ini"
        snapshot = history_dir / f"{timestamp}{suffix}"
        counter = 1
        while snapshot.exists():
            snapshot = history_dir / f"{timestamp}_{counter}{suffix}"
            counter += 1
        shutil.copy2(target, snapshot)
        return snapshot

    def _current_section(self) -> IniSection | None:
        item = self.section_list.currentItem()
        if item is None:
            return None
        section_name = item.data(QtCore.Qt.UserRole)
        for section in self.document.sections:
            if section.name == section_name:
                return section
        return None

    def _selected_section_name(self) -> str | None:
        section = self._current_section()
        return None if section is None else section.name

    def _set_dirty(self, dirty: bool) -> None:
        self._dirty = dirty
        suffix = " *" if dirty else ""
        self.setWindowTitle(f"RapidPy Settings Editor{suffix}")
        self._update_semantic_state()

    def _section_and_key_count(self) -> tuple[int, int]:
        section_count = len(self.document.sections)
        key_count = sum(len(section.entries) for section in self.document.sections)
        return section_count, key_count

    def _refresh_ui(self, preferred_section: str | None = None) -> None:
        channels = next((section.entries for section in self.document.sections if section.name == "Channels"), [])
        self._relay_wiring.legacy = relay_migration_settings({entry.key: entry.value for entry in channels})
        self._relay_wiring.refresh()
        self._refresh_summary_labels()
        self._refresh_section_list(preferred_section)
        self._refresh_history_list()

    def _refresh_summary_labels(self) -> None:
        path_text = str(self.current_path) if self.current_path else "Editor content is not attached to an INI yet"
        self.file_path_label.setText(path_text)
        self.file_path_label.setToolTip(path_text)
        section_count, key_count = self._section_and_key_count()
        self.summary_label.setText(f"{section_count} sections, {key_count} keys")
        snapshot_count = len(self._history_files_for_current_path())
        self.snapshot_label.setText("No snapshots yet" if snapshot_count == 0 else f"{snapshot_count} snapshots")
        self._history_count_pill.setText(f"{snapshot_count} saved")
        self.reload_btn.setEnabled(self.current_path is not None)
        self.save_btn.setEnabled(bool(self.document.sections) or self.current_path is not None)
        self.save_as_btn.setEnabled(bool(self.document.sections))
        self.export_json_btn.setEnabled(bool(self.document.sections))
        has_history = snapshot_count > 0
        self.restore_snapshot_btn.setEnabled(has_history)
        self.open_history_btn.setEnabled(self.current_path is not None)
        self._update_semantic_state()

    def _refresh_section_list(self, preferred_section: str | None = None) -> None:
        if isinstance(preferred_section, str) and not preferred_section.strip():
            preferred_section = None
        if preferred_section is None:
            preferred_section = self._selected_section_name()
        filter_text = self.section_search.text().strip().lower()
        self._updating_sections = True
        self.section_list.clear()
        for section in self.document.sections:
            if filter_text and filter_text not in section.name.lower():
                continue
            item = QtWidgets.QListWidgetItem(section.name)
            item.setData(QtCore.Qt.UserRole, section.name)
            item.setToolTip(f"{section.name} — {len(section.entries)} keys")
            self.section_list.addItem(item)
        self._updating_sections = False

        visible_count = self.section_list.count()
        total_count = len(self.document.sections)
        if filter_text:
            self._section_count_pill.setText(f"{visible_count}/{total_count}")
        else:
            unit = "section" if total_count == 1 else "sections"
            self._section_count_pill.setText(f"{total_count} {unit}")

        if visible_count == 0:
            self.section_title.setText("No section selected")
            self._refresh_entry_table(None)
            return

        target_name = preferred_section
        if target_name:
            for index in range(visible_count):
                item = self.section_list.item(index)
                if item.data(QtCore.Qt.UserRole) == target_name:
                    self.section_list.setCurrentRow(index)
                    break
            else:
                self.section_list.setCurrentRow(0)
        else:
            self.section_list.setCurrentRow(0)

    def _refresh_entry_table(self, section: IniSection | None, preferred_row: int | None = None) -> None:
        self._updating_entries = True
        self.entry_table.setRowCount(0)
        if section is None:
            self.section_title.setText("No section selected")
            self._section_keys_pill.setText("0 keys")
            self.add_entry_btn.setEnabled(False)
            self.remove_entry_btn.setEnabled(False)
            self._updating_entries = False
            return

        self.section_title.setText(section.name)
        key_unit = "key" if len(section.entries) == 1 else "keys"
        self._section_keys_pill.setText(f"{len(section.entries)} {key_unit}")
        self.add_entry_btn.setEnabled(True)
        self.remove_entry_btn.setEnabled(bool(section.entries))
        self.entry_table.setRowCount(len(section.entries))
        for row, entry in enumerate(section.entries):
            key_item = QtWidgets.QTableWidgetItem(entry.key)
            key_item.setFont(self._mono_font)
            value_item = QtWidgets.QTableWidgetItem(entry.value)
            value_item.setFont(self._mono_font)
            self.entry_table.setItem(row, 0, key_item)
            self.entry_table.setItem(row, 1, value_item)
            if section.name == "Channels" and entry.key in (*RELAY_MASK_KEYS, *LEGACY_RELAY_KEYS, "IRMRelay"):
                for item in (key_item, value_item):
                    item.setFlags(item.flags() & ~QtCore.Qt.ItemFlag.ItemIsEditable)
                    item.setToolTip("Legacy entry. Use Edit wiring to change RAPID station wiring.")
        self._updating_entries = False
        if section.entries:
            self.entry_table.selectRow(0 if preferred_row is None else max(0, min(preferred_row, len(section.entries) - 1)))

    def _refresh_history_list(self) -> None:
        self.history_list.clear()
        snapshots = self._history_files_for_current_path()
        for snapshot in snapshots:
            item = QtWidgets.QListWidgetItem(snapshot.stem)
            item.setData(QtCore.Qt.UserRole, str(snapshot))
            item.setToolTip(str(snapshot))
            self.history_list.addItem(item)
        has_snapshots = self.history_list.count() > 0
        self._history_empty_note.setVisible(not has_snapshots)
        self.restore_snapshot_btn.setEnabled(has_snapshots)

    def _load_document(self, path: Path) -> None:
        self.document = load_ini_document(path)
        self.current_path = path
        self._set_dirty(False)
        self._refresh_ui(preferred_section=self.document.sections[0].name if self.document.sections else None)
        self._append_status(f"Loaded {path}")

    def _maybe_save_before_destructive_action(self) -> bool:
        if not self._dirty:
            return True
        response = QtWidgets.QMessageBox.question(
            self,
            "Unsaved Changes",
            "The editor has unsaved changes. Save them first?",
            QtWidgets.QMessageBox.StandardButton.Save
            | QtWidgets.QMessageBox.StandardButton.Discard
            | QtWidgets.QMessageBox.StandardButton.Cancel,
            QtWidgets.QMessageBox.StandardButton.Save,
        )
        if response == QtWidgets.QMessageBox.StandardButton.Cancel:
            return False
        if response == QtWidgets.QMessageBox.StandardButton.Discard:
            return True
        return self._save_current_file()

    def _save_document_to(self, target: Path) -> bool:
        self._show_pending_safety()
        try:
            snapshot = self._create_snapshot(target)
            save_ini_document(self.document, target)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Save Failed", str(exc))
            self._append_status(f"Save failed: {exc}")
            return False
        self.current_path = target
        self._set_dirty(False)
        self._refresh_ui(preferred_section=self._selected_section_name())
        if snapshot is None:
            self._append_status(f"Saved {target}")
        else:
            self._append_status(f"Saved {target} after snapshotting {snapshot.name}")
        return True

    def _load_defaults(self) -> None:
        if not DEFAULT_INI_PATH.exists():
            QtWidgets.QMessageBox.warning(self, "Defaults Missing", f"Could not find {DEFAULT_INI_PATH}")
            return
        if not self._maybe_save_before_destructive_action():
            return
        self._load_document(DEFAULT_INI_PATH)

    def _open_ini(self) -> None:
        if not self._maybe_save_before_destructive_action():
            return
        selected, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Open INI File",
            str((self.current_path or DEFAULT_INI_PATH).parent),
            "INI files (*.ini);;All files (*.*)",
        )
        if not selected:
            return
        self._load_document(Path(selected))

    def _reload_current_file(self) -> None:
        if self.current_path is None:
            return
        if not self._maybe_save_before_destructive_action():
            return
        self._load_document(self.current_path)

    def _save_current_file(self) -> bool:
        if self.current_path is None:
            return self._save_as()
        return self._save_document_to(self.current_path)

    def _save_as(self) -> bool:
        selected, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save INI File",
            str(self.current_path or DEFAULT_INI_PATH),
            "INI files (*.ini);;All files (*.*)",
        )
        if not selected:
            return False
        return self._save_document_to(Path(selected))

    def _export_json(self) -> None:
        selected, _filter = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export JSON",
            str((self.current_path or DEFAULT_INI_PATH).with_suffix(".json")),
            "JSON files (*.json)",
        )
        if not selected:
            return
        target = Path(selected)
        try:
            target.write_text(json.dumps(document_to_json_payload(self.document), indent=2), encoding="utf-8")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Export Failed", str(exc))
            self._append_status(f"JSON export failed: {exc}")
            return
        self._append_status(f"Exported JSON to {target}")

    def _import_json(self) -> None:
        if not self._maybe_save_before_destructive_action():
            return
        selected, _filter = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Import JSON",
            str((self.current_path or DEFAULT_INI_PATH).with_suffix(".json")),
            "JSON files (*.json)",
        )
        if not selected:
            return
        try:
            payload = json.loads(Path(selected).read_text(encoding="utf-8"))
            self.document = document_from_json_payload(payload)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Import Failed", str(exc))
            self._append_status(f"JSON import failed: {exc}")
            return
        self._set_dirty(True)
        self._refresh_ui(preferred_section=self.document.sections[0].name if self.document.sections else None)
        self._append_status(f"Loaded JSON into editor from {selected}")

    def _on_section_selection_changed(self, _row: int) -> None:
        if self._updating_sections:
            return
        self._refresh_entry_table(self._current_section())

    def _add_section(self) -> None:
        name, accepted = QtWidgets.QInputDialog.getText(self, "Add Section", "Section name:")
        name = name.strip()
        if not accepted or not name:
            return
        if any(section.name == name for section in self.document.sections):
            QtWidgets.QMessageBox.warning(self, "Duplicate Section", f"Section {name} already exists.")
            return
        self.document.sections.append(IniSection(name=name))
        self._set_dirty(True)
        self._refresh_ui(preferred_section=name)
        self._append_status(f"Added section {name}")

    def _rename_section(self) -> None:
        section = self._current_section()
        if section is None:
            return
        name, accepted = QtWidgets.QInputDialog.getText(self, "Rename Section", "Section name:", text=section.name)
        name = name.strip()
        if not accepted or not name or name == section.name:
            return
        if any(other.name == name for other in self.document.sections if other is not section):
            QtWidgets.QMessageBox.warning(self, "Duplicate Section", f"Section {name} already exists.")
            return
        old_name = section.name
        section.name = name
        self._set_dirty(True)
        self._refresh_ui(preferred_section=name)
        self._append_status(f"Renamed section {old_name} to {name}")

    def _remove_section(self) -> None:
        section = self._current_section()
        if section is None:
            return
        response = QtWidgets.QMessageBox.question(
            self,
            "Remove Section",
            f"Remove section {section.name} and all of its keys?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if response != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.document.sections = [item for item in self.document.sections if item is not section]
        self._set_dirty(True)
        next_section = self.document.sections[0].name if self.document.sections else None
        self._refresh_ui(preferred_section=next_section)
        self._append_status(f"Removed section {section.name}")

    def _add_entry(self) -> None:
        section = self._current_section()
        if section is None:
            return
        key, accepted = QtWidgets.QInputDialog.getText(self, "Add Key", "Key name:")
        key = key.strip()
        if not accepted or not key:
            return
        if any(entry.key == key for entry in section.entries):
            QtWidgets.QMessageBox.warning(self, "Duplicate Key", f"Key {key} already exists in {section.name}.")
            return
        value, accepted = QtWidgets.QInputDialog.getText(self, "Add Key", f"Value for {key}:")
        if not accepted:
            return
        section.entries.append(IniEntry(key=key, value=value.strip()))
        self._set_dirty(True)
        self._refresh_entry_table(section, preferred_row=len(section.entries) - 1)
        self._refresh_summary_labels()
        self._append_status(f"Added key {key} to {section.name}")

    def _remove_selected_entries(self) -> None:
        section = self._current_section()
        if section is None:
            return
        rows = sorted({index.row() for index in self.entry_table.selectionModel().selectedRows()}, reverse=True)
        if not rows:
            return
        removed_keys = [section.entries[row].key for row in rows]
        for row in rows:
            del section.entries[row]
        self._set_dirty(True)
        self._refresh_entry_table(section, preferred_row=min(rows[-1], max(0, len(section.entries) - 1)) if section.entries else None)
        self._refresh_summary_labels()
        self._append_status(f"Removed {', '.join(removed_keys)} from {section.name}")

    def _on_entry_item_changed(self, item: QtWidgets.QTableWidgetItem) -> None:
        if self._updating_entries:
            return
        section = self._current_section()
        if section is None:
            return
        row = item.row()
        if row >= len(section.entries):
            return
        entry = section.entries[row]
        if item.column() == 0:
            new_key = item.text().strip()
            if not new_key:
                QtWidgets.QMessageBox.warning(self, "Invalid Key", "Key names cannot be empty.")
                self._refresh_entry_table(section, preferred_row=row)
                return
            if any(other.key == new_key for index, other in enumerate(section.entries) if index != row):
                QtWidgets.QMessageBox.warning(self, "Duplicate Key", f"Key {new_key} already exists in {section.name}.")
                self._refresh_entry_table(section, preferred_row=row)
                return
            if entry.key != new_key:
                old_key = entry.key
                entry.key = new_key
                self._set_dirty(True)
                self._refresh_summary_labels()
                self._append_status(f"Renamed key {old_key} to {new_key} in {section.name}")
                if section.name == "Channels" and {old_key, new_key}.intersection(RELAY_MASK_KEYS):
                    self._refresh_entry_table(section, preferred_row=row)
            return
        new_value = item.text().strip()
        if entry.value != new_value:
            entry.value = new_value
            self._set_dirty(True)
            self._append_status(f"Updated {section.name}.{entry.key}")

    def _load_selected_snapshot_into_editor(self) -> None:
        item = self.history_list.currentItem()
        if item is None:
            return
        snapshot_path = Path(str(item.data(QtCore.Qt.UserRole)))
        try:
            self.document = load_ini_document(snapshot_path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Snapshot Load Failed", str(exc))
            self._append_status(f"Snapshot load failed: {exc}")
            return
        self._set_dirty(True)
        self._refresh_ui(preferred_section=self.document.sections[0].name if self.document.sections else None)
        self._append_status(f"Loaded snapshot {snapshot_path.name} into the editor. Save to write it back to the active INI.")

    def _open_history_folder(self) -> None:
        if self.current_path is None:
            return
        history_dir = self._history_dir_for(self.current_path)
        history_dir.mkdir(parents=True, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(history_dir)))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._maybe_save_before_destructive_action():
            event.accept()
            return
        event.ignore()


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    set_app_icon(app, _ICON_NAME, _ASSETS_DIR)
    window = MainWindow()
    set_app_icon(window, _ICON_NAME, _ASSETS_DIR)
    window.show()
    return app.exec()
