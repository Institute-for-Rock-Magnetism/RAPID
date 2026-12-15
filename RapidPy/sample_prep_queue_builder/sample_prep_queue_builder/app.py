from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.io.cit_sam import CitSamEntry, CitSamHeader, read_cit_sam, write_cit_sam
from rapid_main.queue_compiler import QueueOptions, QueueSample, compile_queue
from rapidpy_common.glass import (
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
)
from rapidpy_common.ui import (
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
)


_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_ICON_NAME = "sample_prep_queue_builder_icon.png"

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
        if (
            not show_prefix
            or message.upper().startswith(f"{prefix} —")
            or message.upper().startswith(f"{prefix}:")
        )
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


def _build_module_qss() -> str:
    check_svg = _ASSETS_DIR / "check_white.svg"
    if check_svg.is_file():
        check_rule = f"image: url({check_svg.as_posix()});"
        checked_bg = GLASS.maroon
    else:
        check_rule = ""
        checked_bg = (
            f"qradialgradient(cx:0.5, cy:0.5, radius:0.6, fx:0.5, fy:0.5, "
            f"stop:0 {GLASS.maroon}, stop:0.55 {GLASS.maroon}, stop:0.62 {GLASS.gold}, stop:1 {GLASS.gold})"
        )
    return f"""
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.92), stop:1 rgba(255, 250, 248, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#brandMark {{
    background: transparent;
    border: none;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 252, 250, 0.72));
    border: 1px solid rgba(255, 255, 255, 0.95);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 15px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 249, 246, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-radius: 15px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#summaryStrip {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.84), stop:1 rgba(255, 250, 247, 0.68));
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 14px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#metricTile {{
    background: rgba(255, 255, 255, 0.80);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-left: 3.5px solid rgba(122, 2, 25, 0.35);
    border-radius: 10px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#metricTile[accent="maroon"] {{
    border-left: 3.5px solid {GLASS.maroon};
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#metricTile[accent="gold"] {{
    border-left: 3.5px solid #c98a00;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#metricTile[accent="teal"] {{
    border-left: 3.5px solid {GLASS.teal};
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#metricTile[accent="ready"] {{
    border-left: 3.5px solid #15803d;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#metricTile[accent="warning"] {{
    border-left: 3.5px solid #b45309;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#metricKey {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 740;
    letter-spacing: 0.7px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#metricValue {{
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 14.5px;
    font-weight: 780;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#metricValue[emphasis="maroon"] {{
    color: {GLASS.maroon_dark};
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#metricValue[emphasis="teal"] {{
    color: #0d5c56;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#metricSub {{
    color: {GLASS.muted};
    font-size: 10px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13.5px;
    font-weight: 760;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#fieldLabel {{
    color: #3d3134;
    font-size: 11px;
    font-weight: 660;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#subtitle,
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#metaPill {{
    background: rgba(122, 2, 25, 0.08);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 8px;
    padding: 2px 9px;
    color: {GLASS.maroon_dark};
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QFrame#panelDivider {{
    background: rgba(122, 2, 25, 0.14);
    min-width: 1px;
    max-width: 1px;
    margin: 2px 4px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#statusChip {{
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 9px;
    padding: 4px 10px;
    color: #3f3235;
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.45);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.92);
    border-color: rgba(202, 138, 4, 0.50);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.48);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#statusChip[status="error"],
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.50);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.48);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton {{
    min-height: 22px;
    padding: 4px 12px;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 620;
    color: #261E21;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.96), stop:1 rgba(250, 245, 242, 0.84));
    border: 1px solid rgba(122, 2, 25, 0.28);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton:hover {{
    background: rgba(255, 255, 255, 1.0);
    border-color: rgba(122, 2, 25, 0.56);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: rgba(56, 46, 48, 0.44);
    background: rgba(255, 255, 255, 0.42);
    border: 1px dashed rgba(122, 2, 25, 0.22);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    font-weight: 720;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.82);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLineEdit,
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QSpinBox {{
    min-height: 21px;
    background: rgba(255, 255, 255, 0.94);
    border: 1px solid rgba(122, 2, 25, 0.26);
    border-radius: 9px;
    padding: 3px 8px;
    color: #261E21;
    font-size: 11px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QSpinBox {{
    padding-right: 28px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-weight: 660;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QLineEdit:focus,
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QSpinBox:focus {{
    border: 2px solid {GLASS.maroon};
    background: #ffffff;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QCheckBox {{
    color: #261E21;
    font-size: 11px;
    font-weight: 600;
    spacing: 7px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QCheckBox::indicator,
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QTableWidget::indicator {{
    width: 15px;
    height: 15px;
    background: #ffffff;
    border: 1.5px solid rgba(122, 2, 25, 0.55);
    border-radius: 4px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QCheckBox::indicator:hover,
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QTableWidget::indicator:hover {{
    border-color: {GLASS.maroon};
    background: #fdf6f7;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QCheckBox::indicator:checked,
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QTableWidget::indicator:checked {{
    background: {checked_bg};
    border: 1.5px solid {GLASS.maroon_dark};
    {check_rule}
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QCheckBox:focus {{
    color: {GLASS.maroon_dark};
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QTableWidget {{
    background: rgba(255, 255, 255, 0.94);
    alternate-background-color: rgba(250, 245, 241, 0.88);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 11px;
    gridline-color: rgba(122, 2, 25, 0.10);
    selection-background-color: rgba(122, 2, 25, 0.11);
    selection-color: #261E21;
    font-size: 11px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QTableWidget::item {{
    padding: 3px 6px;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QTableWidget QHeaderView::section {{
    background: #f6eeeb;
    border: none;
    border-right: 1px solid rgba(122, 2, 25, 0.12);
    border-bottom: 1.5px solid rgba(122, 2, 25, 0.24);
    padding: 5px 7px;
    color: {GLASS.maroon_dark};
    font-size: 10.5px;
    font-weight: 720;
}}
QMainWindow#samplePrepQueueBuilderWindow QWidget#glassBackdrop QPlainTextEdit#console {{
    background: #251a1e;
    color: #fff3d1;
    border-radius: 11px;
    border: 1px solid rgba(253, 181, 21, 0.34);
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#samplePrepQueueBuilderWindow QStatusBar {{
    background: rgba(255, 252, 250, 0.92);
    border-top: 1px solid rgba(122, 2, 25, 0.16);
    color: #4f4144;
    font-size: 11px;
    padding: 2px 10px;
}}
"""


SAMPLE_PREP_QSS = _build_module_qss()


class MainWindow(QtWidgets.QMainWindow):
    _DEFAULT_WINDOW_SIZE = (1360, 860)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("samplePrepQueueBuilderWindow")
        self.setWindowTitle("Sample Prep and Queue Builder")
        self.setAccessibleName("Sample Prep and Queue Builder")
        self.setMinimumSize(960, 620)
        self.resize(*self._DEFAULT_WINDOW_SIZE)

        workspace = QtWidgets.QWidget(self)
        root = QtWidgets.QVBoxLayout(workspace)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        self._header = install_glass_shell(
            self,
            workspace,
            title="Sample Prep and Queue Builder",
            subtitle="Load CIT .sam localities, configure tray orientation options, compile VB6-compatible queues, and export JSON",
            badge="QUEUE BUILDER",
            margins=10,
        )
        icon = load_app_icon(_ICON_NAME, _ASSETS_DIR)
        if not icon.isNull():
            brand_mark = QtWidgets.QLabel(self._header)
            brand_mark.setObjectName("brandMark")
            brand_mark.setPixmap(icon.pixmap(36, 36))
            brand_mark.setFixedSize(38, 38)
            brand_mark.setAccessibleName("Sample Prep and Queue Builder icon")
            header_layout = self._header.layout()
            if isinstance(header_layout, QtWidgets.QHBoxLayout):
                header_layout.insertWidget(0, brand_mark)

        root.addWidget(self._build_summary_strip())
        root.addWidget(self._build_inputs())

        tables_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        tables_split.setChildrenCollapsible(False)
        tables_split.setHandleWidth(8)
        tables_split.addWidget(self._build_samples_card())
        tables_split.addWidget(self._build_queue_card())
        tables_split.setStretchFactor(0, 11)
        tables_split.setStretchFactor(1, 9)
        tables_split.setSizes([720, 560])

        vertical_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        vertical_split.setChildrenCollapsible(False)
        vertical_split.setHandleWidth(7)
        vertical_split.addWidget(tables_split)
        vertical_split.addWidget(self._build_log_card())
        vertical_split.setStretchFactor(0, 6)
        vertical_split.setStretchFactor(1, 1)
        vertical_split.setSizes([512, 92])
        root.addWidget(vertical_split, 1)

        self._build_status_bar()
        self.setStyleSheet(SAMPLE_PREP_QSS)
        self._configure_tab_order()
        self._set_status("Select a CIT .sam file to load and compile a queue.", "ready")

    @staticmethod
    def _make_card_header(
        eyebrow: str,
        title: str,
        trailing: QtWidgets.QWidget | None = None,
        *,
        hint_text: str = "",
    ) -> QtWidgets.QHBoxLayout:
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        text_col = QtWidgets.QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        eyebrow_lbl = QtWidgets.QLabel(eyebrow)
        eyebrow_lbl.setObjectName("sectionEyebrow")
        title_lbl = QtWidgets.QLabel(title)
        title_lbl.setObjectName("cardTitle")
        text_col.addWidget(eyebrow_lbl)
        text_col.addWidget(title_lbl)
        row.addLayout(text_col, stretch=0)
        if hint_text:
            hint_lbl = QtWidgets.QLabel(hint_text)
            hint_lbl.setObjectName("hint")
            hint_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(hint_lbl, stretch=1)
        else:
            row.addStretch(1)
        if trailing is not None:
            row.addWidget(
                trailing,
                0,
                QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
            )
        return row

    @staticmethod
    def _make_metric_tile(
        key: str,
        initial_value: str,
        subtext: str,
        *,
        accent: str = "",
        emphasis: str = "",
    ) -> tuple[QtWidgets.QFrame, QtWidgets.QLabel, QtWidgets.QLabel]:
        tile = QtWidgets.QFrame()
        tile.setObjectName("metricTile")
        if accent:
            tile.setProperty("accent", accent)
        layout = QtWidgets.QVBoxLayout(tile)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(1)
        key_lbl = QtWidgets.QLabel(key)
        key_lbl.setObjectName("metricKey")
        val_lbl = QtWidgets.QLabel(initial_value)
        val_lbl.setObjectName("metricValue")
        val_lbl.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        val_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        if emphasis:
            val_lbl.setProperty("emphasis", emphasis)
        sub_lbl = QtWidgets.QLabel(subtext)
        sub_lbl.setObjectName("metricSub")
        sub_lbl.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(key_lbl)
        layout.addWidget(val_lbl)
        layout.addWidget(sub_lbl)
        return tile, val_lbl, sub_lbl

    def _build_summary_strip(self) -> QtWidgets.QFrame:
        strip = QtWidgets.QFrame()
        strip.setObjectName("summaryStrip")
        layout = QtWidgets.QHBoxLayout(strip)
        layout.setContentsMargins(7, 5, 7, 5)
        layout.setSpacing(7)

        self._sam_tile, self._metric_sam_val, self._metric_sam_sub = self._make_metric_tile(
            "ACTIVE SAM FILE",
            "None loaded",
            "Browse and load a CIT .sam locality",
            accent="teal",
            emphasis="teal",
        )
        self._samples_tile, self._metric_samples_val, self._metric_samples_sub = self._make_metric_tile(
            "LOADED SAMPLES",
            "0 samples",
            "Load a CIT .sam locality",
            accent="maroon",
            emphasis="maroon",
        )
        self._queue_tile, self._metric_queue_val, self._metric_queue_sub = self._make_metric_tile(
            "COMPILED QUEUE",
            "0 commands",
            "Compile queue after loading samples",
            accent="gold",
        )
        self._export_tile, self._metric_export_val, self._metric_export_sub = self._make_metric_tile(
            "LAST OUTPUT FOLDER",
            "None yet",
            "No files exported yet",
            accent="ready",
        )

        for tile in (self._sam_tile, self._samples_tile, self._queue_tile, self._export_tile):
            layout.addWidget(tile, stretch=1)
        apply_glass_shadow(strip, blur=20, offset_y=4, alpha=24)
        return strip

    def _build_inputs(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        outer = QtWidgets.QHBoxLayout(card)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(12)

        # ---- Left section: CIT SAM Inputs & Export Actions ----
        left_col = QtWidgets.QVBoxLayout()
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(6)
        left_col.addLayout(self._make_card_header("CIT SAM INPUTS", "Files & Workflow Actions"))

        file_grid = QtWidgets.QGridLayout()
        file_grid.setContentsMargins(0, 0, 0, 0)
        file_grid.setHorizontalSpacing(8)
        file_grid.setVerticalSpacing(6)
        file_grid.setColumnStretch(1, 1)

        sam_lbl = QtWidgets.QLabel("SAM file")
        sam_lbl.setObjectName("fieldLabel")
        self.sam_path = QtWidgets.QLineEdit()
        self.sam_path.setPlaceholderText("Select a CIT-format .sam file")
        self.sam_path.setAccessibleName("CIT SAM file path")
        self.sam_path.setToolTip("Path to the source CIT-format .sam locality file.")
        sam_lbl.setBuddy(self.sam_path)

        self._browse_sam_btn = QtWidgets.QPushButton("Browse")
        self._browse_sam_btn.setMinimumWidth(74)
        self._browse_sam_btn.setAccessibleName("Browse for SAM file")
        self._browse_sam_btn.setToolTip("Choose a CIT-format .sam file from disk.")
        self._browse_sam_btn.clicked.connect(self._browse_sam)

        self._load_sam_btn = QtWidgets.QPushButton("Load")
        self._load_sam_btn.setObjectName("accent")
        self._load_sam_btn.setMinimumWidth(74)
        self._load_sam_btn.setAccessibleName("Load SAM file")
        self._load_sam_btn.setToolTip("Read specimen entries from the selected .sam file into the table.")
        self._load_sam_btn.clicked.connect(self._load_sam)

        file_grid.addWidget(sam_lbl, 0, 0)
        file_grid.addWidget(self.sam_path, 0, 1)
        file_grid.addWidget(self._browse_sam_btn, 0, 2)
        file_grid.addWidget(self._load_sam_btn, 0, 3)

        out_lbl = QtWidgets.QLabel("Output folder")
        out_lbl.setObjectName("fieldLabel")
        self.output_dir = QtWidgets.QLineEdit(str(Path.cwd() / "sample_prep_output"))
        self.output_dir.setAccessibleName("Output folder path")
        self.output_dir.setToolTip("Destination directory for compiled_queue.json and updated_locality.sam.")
        out_lbl.setBuddy(self.output_dir)

        self._browse_out_btn = QtWidgets.QPushButton("Browse")
        self._browse_out_btn.setMinimumWidth(74)
        self._browse_out_btn.setAccessibleName("Browse for output folder")
        self._browse_out_btn.setToolTip("Choose the folder where exported queue and SAM files will be written.")
        self._browse_out_btn.clicked.connect(self._browse_output)

        file_grid.addWidget(out_lbl, 1, 0)
        file_grid.addWidget(self.output_dir, 1, 1, 1, 2)
        file_grid.addWidget(self._browse_out_btn, 1, 3)
        left_col.addLayout(file_grid)

        actions_row = QtWidgets.QHBoxLayout()
        actions_row.setContentsMargins(0, 2, 0, 0)
        actions_row.setSpacing(8)

        self._compile_btn = QtWidgets.QPushButton("Compile Queue")
        self._compile_btn.setObjectName("accent")
        self._compile_btn.setAccessibleName("Compile measurement queue")
        self._compile_btn.setToolTip("Generate the ordered VB6-compatible command sequence from sample assignments.")
        self._compile_btn.clicked.connect(self._compile_queue)

        self._save_btn = QtWidgets.QPushButton("Export Queue JSON")
        self._save_btn.setAccessibleName("Export compiled queue JSON")
        self._save_btn.setToolTip("Write compiled_queue.json into the selected output folder.")
        self._save_btn.clicked.connect(self._save_queue_json)

        self._save_sam_btn = QtWidgets.QPushButton("Save SAM Copy")
        self._save_sam_btn.setAccessibleName("Save updated SAM copy")
        self._save_sam_btn.setToolTip("Write updated_locality.sam using the current specimen names and loaded header.")
        self._save_sam_btn.clicked.connect(self._save_sam_copy)

        actions_row.addWidget(self._compile_btn)
        actions_row.addWidget(self._save_btn)
        actions_row.addWidget(self._save_sam_btn)
        actions_row.addStretch(1)
        left_col.addStretch(1)
        left_col.addLayout(actions_row)

        outer.addLayout(left_col, stretch=16)

        divider = QtWidgets.QFrame()
        divider.setObjectName("panelDivider")
        divider.setFrameShape(QtWidgets.QFrame.Shape.VLine)
        outer.addWidget(divider)

        # ---- Right section: Queue Compilation Options ----
        right_col = QtWidgets.QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(6)
        right_col.addLayout(self._make_card_header("QUEUE COMPILER", "Tray & Holder Options"))

        opts_grid = QtWidgets.QGridLayout()
        opts_grid.setContentsMargins(0, 0, 0, 0)
        opts_grid.setHorizontalSpacing(20)
        opts_grid.setVerticalSpacing(5)
        opts_grid.setColumnStretch(2, 1)

        self.opt_ascending = QtWidgets.QCheckBox("Ascending order")
        self.opt_ascending.setChecked(True)
        self.opt_ascending.setAccessibleName("Compile holes in ascending order")
        self.opt_ascending.setToolTip("Order specimen measurements from lowest hole number to highest.")

        self.opt_load_return = QtWidgets.QCheckBox("Load return")
        self.opt_load_return.setChecked(True)
        self.opt_load_return.setAccessibleName("Insert load return command")
        self.opt_load_return.setToolTip("Insert a Goto return command after the primary measurement pass.")

        self.opt_do_return = QtWidgets.QCheckBox("Final return")
        self.opt_do_return.setChecked(True)
        self.opt_do_return.setAccessibleName("Insert final return command")
        self.opt_do_return.setToolTip("Append a final Goto return command at the end of the compiled queue.")

        self.opt_repeat_holder = QtWidgets.QCheckBox("Repeat holder")
        self.opt_repeat_holder.setChecked(True)
        self.opt_repeat_holder.setAccessibleName("Insert periodic holder blank measurements")
        self.opt_repeat_holder.setToolTip("Periodically insert empty-hole Holder blank measurements between specimens.")

        self.opt_xy = QtWidgets.QCheckBox("Use XY table load position")
        self.opt_xy.setChecked(True)
        self.opt_xy.setAccessibleName("Use XY table load position")
        self.opt_xy.setToolTip("Use the XY table load position (-1) for return and flip commands.")

        opts_grid.addWidget(self.opt_ascending, 0, 0)
        opts_grid.addWidget(self.opt_load_return, 0, 1)
        opts_grid.addWidget(self.opt_do_return, 1, 0)
        opts_grid.addWidget(self.opt_repeat_holder, 1, 1)
        opts_grid.addWidget(self.opt_xy, 2, 0, 1, 2)
        right_col.addLayout(opts_grid)

        interval_row = QtWidgets.QHBoxLayout()
        interval_row.setContentsMargins(0, 2, 0, 0)
        interval_row.setSpacing(8)
        interval_lbl = QtWidgets.QLabel("Samples between holder")
        interval_lbl.setObjectName("fieldLabel")
        self.samples_between_holder = QtWidgets.QSpinBox()
        self.samples_between_holder.setRange(1, 100)
        self.samples_between_holder.setValue(8)
        self.samples_between_holder.setFixedWidth(124)
        self.samples_between_holder.setAccessibleName("Samples between holder measurements, 1 to 100 samples")
        self.samples_between_holder.setToolTip("Number of measured samples before inserting the next Holder blank (1–100 samples).")
        interval_lbl.setBuddy(self.samples_between_holder)

        interval_hint = QtWidgets.QLabel("1–100 samples")
        interval_hint.setObjectName("hint")

        interval_row.addWidget(interval_lbl)
        interval_row.addWidget(self.samples_between_holder)
        interval_row.addWidget(interval_hint)
        interval_row.addStretch(1)
        right_col.addStretch(1)
        right_col.addLayout(interval_row)

        outer.addLayout(right_col, stretch=8)
        apply_glass_shadow(card, blur=24, offset_y=6, alpha=28)
        return card

    def _build_samples_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("liveHeroCard")
        vl = QtWidgets.QVBoxLayout(card)
        vl.setContentsMargins(12, 8, 12, 9)
        vl.setSpacing(6)

        self._samples_count_pill = QtWidgets.QLabel("0 rows")
        self._samples_count_pill.setObjectName("metaPill")
        self._samples_count_pill.setAccessibleName("Sample assignment row count")
        vl.addLayout(
            self._make_card_header(
                "TRAY LAYOUT",
                "Sample Assignments",
                self._samples_count_pill,
                hint_text="Double-click cells to edit · toggle Do Up / Do Both",
            )
        )

        self.samples = QtWidgets.QTableWidget(0, 6)
        self.samples.setHorizontalHeaderLabels(["Hole", "Sample", "File ID", "Do Up", "Do Both", "Steps"])
        self.samples.setAccessibleName("Sample assignments table")
        self.samples.setAccessibleDescription(
            "Editable tray assignments specifying Hole number, Sample name, File ID, Do Up, Do Both, and Steps count."
        )
        header_tooltips = (
            "Tray hole index (integer >= 1)",
            "Specimen name from the CIT .sam file",
            "File group identifier (typically .sam stem)",
            "Measure specimen in upright orientation",
            "Measure both upright and inverted orientations",
            "Measurement step count per specimen (integer >= 1)",
        )
        for col, tip in enumerate(header_tooltips):
            item = self.samples.horizontalHeaderItem(col)
            if item is not None:
                item.setToolTip(tip)

        hdr = self.samples.horizontalHeader()
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setMinimumSectionSize(54)
        self.samples.setColumnWidth(3, 58)
        self.samples.setColumnWidth(4, 66)
        self.samples.verticalHeader().setVisible(False)
        self.samples.verticalHeader().setDefaultSectionSize(27)
        self.samples.setAlternatingRowColors(True)
        vl.addWidget(self.samples, 1)

        apply_glass_shadow(card, blur=24, offset_y=6, alpha=28)
        return card

    def _build_queue_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        vl = QtWidgets.QVBoxLayout(card)
        vl.setContentsMargins(12, 8, 12, 9)
        vl.setSpacing(6)

        self._queue_count_pill = QtWidgets.QLabel("0 commands")
        self._queue_count_pill.setObjectName("metaPill")
        self._queue_count_pill.setAccessibleName("Compiled queue command count")
        vl.addLayout(
            self._make_card_header(
                "EXECUTION PLAN",
                "Compiled Queue",
                self._queue_count_pill,
                hint_text="Read-only VB6-compatible command sequence",
            )
        )

        self.queue = QtWidgets.QTableWidget(0, 5)
        self.queue.setHorizontalHeaderLabels(["#", "Command", "Hole", "File ID", "Sample"])
        self.queue.setAccessibleName("Compiled queue table")
        self.queue.setAccessibleDescription(
            "Read-only ordered queue showing step index, command type, target hole, file ID, and sample name."
        )
        queue_tooltips = (
            "1-based execution order in the compiled queue",
            "Queue command type (InitUp, Holder, Meas, Flip, Goto)",
            "Target hole or marker (-1 = XY load position; Holder at 0 uses the empty holder slot)",
            "File group identifier",
            "Specimen name for Meas commands",
        )
        for col, tip in enumerate(queue_tooltips):
            item = self.queue.horizontalHeaderItem(col)
            if item is not None:
                item.setToolTip(tip)

        hdr = self.queue.horizontalHeader()
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setMinimumSectionSize(46)
        self.queue.verticalHeader().setVisible(False)
        self.queue.verticalHeader().setDefaultSectionSize(27)
        self.queue.setAlternatingRowColors(True)
        self.queue.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        vl.addWidget(self.queue, 1)

        apply_glass_shadow(card, blur=24, offset_y=6, alpha=28)
        return card

    def _build_log_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        vl = QtWidgets.QVBoxLayout(card)
        vl.setContentsMargins(12, 8, 12, 9)
        vl.setSpacing(6)

        self._log_count_pill = QtWidgets.QLabel("0 entries")
        self._log_count_pill.setObjectName("metaPill")
        self._log_count_pill.setAccessibleName("Run log entry count")
        vl.addLayout(
            self._make_card_header(
                "SESSION ACTIVITY",
                "Run Log",
                self._log_count_pill,
                hint_text="File loads, queue compilations, and exports",
            )
        )

        self.log = QtWidgets.QPlainTextEdit()
        self.log.setObjectName("console")
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(62)
        self.log.setPlaceholderText("Load a CIT .sam file, compile the queue, or export output files to see activity here.")
        self.log.setAccessibleName("Run log console")
        vl.addWidget(self.log, 1)

        apply_glass_shadow(card, blur=20, offset_y=5, alpha=24)
        return card

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        bar.setSizeGripEnabled(True)
        self._status_bar_hint = QtWidgets.QLabel("Offline prep · CIT .sam -> VB6 queue JSON")
        self._status_bar_hint.setObjectName("hint")
        bar.addPermanentWidget(self._status_bar_hint)

    def _configure_tab_order(self) -> None:
        chain: list[QtWidgets.QWidget] = [
            self.sam_path,
            self._browse_sam_btn,
            self._load_sam_btn,
            self.output_dir,
            self._browse_out_btn,
            self.opt_ascending,
            self.opt_load_return,
            self.opt_do_return,
            self.opt_repeat_holder,
            self.opt_xy,
            self.samples_between_holder,
            self._compile_btn,
            self._save_btn,
            self._save_sam_btn,
            self.samples,
            self.queue,
            self.log,
        ]
        for first, second in zip(chain, chain[1:]):
            self.setTabOrder(first, second)

    def _set_status(self, message: str, level: str = "neutral") -> None:
        _set_semantic_chip(
            self._header.status_chip,
            message,
            level,
            accessible_name="Sample Prep and Queue Builder status",
            show_prefix=True,
        )
        prefix = _STATUS_PREFIXES.get(level.strip().lower(), "STATUS")
        self.statusBar().showMessage(f"{prefix} — {message}")

    @staticmethod
    def _style_command_item(item: QtWidgets.QTableWidgetItem, command_type: str) -> None:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
        item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        palette_map: dict[str, tuple[str, str | None]] = {
            "Meas": ("#261E21", None),
            "Holder": ("#0d5c56", "#e6f6f4"),
            "Goto": ("#7c4d03", "#fef5dd"),
            "Flip": ("#7A0219", "#fae6ea"),
            "InitUp": ("#7A0219", "#fae6ea"),
        }
        fg_hex, bg_hex = palette_map.get(command_type, ("#261E21", None))
        item.setForeground(QtGui.QBrush(QtGui.QColor(fg_hex)))
        if bg_hex is not None:
            item.setBackground(QtGui.QBrush(QtGui.QColor(bg_hex)))

    def _append(self, text: str) -> None:
        self.log.appendPlainText(text)
        log_lines = self.log.document().blockCount()
        self._log_count_pill.setText(f"{log_lines} {'entry' if log_lines == 1 else 'entries'}")

    def _browse_sam(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Select .sam file", "", "SAM files (*.sam);;All files (*)"
        )
        if path:
            self.sam_path.setText(path)

    def _browse_output(self) -> None:
        path = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Select output folder", self.output_dir.text().strip()
        )
        if path:
            self.output_dir.setText(path)

    def _load_sam(self) -> None:
        path = Path(self.sam_path.text().strip())
        if not path.exists():
            self._set_status("Select a valid .sam file first.", "warning")
            QtWidgets.QMessageBox.warning(self, "Load SAM", "Select a valid .sam file first.")
            return
        try:
            header, entries = read_cit_sam(path)
        except Exception as exc:
            self._set_status("Failed to load SAM file.", "error")
            QtWidgets.QMessageBox.warning(self, "Load SAM", str(exc))
            return

        self.samples.setRowCount(0)
        file_id = path.stem
        mono_font = QtGui.QFont("Consolas")
        mono_font.setStyleHint(QtGui.QFont.StyleHint.Monospace)
        for idx, entry in enumerate(entries, start=1):
            row = self.samples.rowCount()
            self.samples.insertRow(row)

            hole_item = QtWidgets.QTableWidgetItem(str(idx))
            hole_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            hole_item.setFont(mono_font)
            self.samples.setItem(row, 0, hole_item)

            sample_item = QtWidgets.QTableWidgetItem(entry.specimen_name)
            sample_font = sample_item.font()
            sample_font.setBold(True)
            sample_item.setFont(sample_font)
            self.samples.setItem(row, 1, sample_item)
            self.samples.setItem(row, 2, QtWidgets.QTableWidgetItem(file_id))

            do_up = QtWidgets.QTableWidgetItem()
            do_up.setFlags(do_up.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            do_up.setCheckState(QtCore.Qt.CheckState.Checked)
            do_up.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.samples.setItem(row, 3, do_up)

            do_both = QtWidgets.QTableWidgetItem()
            do_both.setFlags(do_both.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            do_both.setCheckState(QtCore.Qt.CheckState.Unchecked)
            do_both.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.samples.setItem(row, 4, do_both)

            steps_item = QtWidgets.QTableWidgetItem("1")
            steps_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            steps_item.setFont(mono_font)
            self.samples.setItem(row, 5, steps_item)

        self._sam_header = header
        self._sam_entries = entries
        row_count = len(entries)
        self._append(f"Loaded {row_count} samples from {path.name} (format={header.format_id}).")
        self._metric_sam_val.setText(path.name)
        self._metric_sam_val.setToolTip(str(path))
        self._metric_sam_sub.setText(f"Format: {header.format_id or 'CIT'}")
        self._metric_samples_val.setText(f"{row_count} {'sample' if row_count == 1 else 'samples'}")
        self._metric_samples_sub.setText("Defaults: upright · 1 step per sample")
        self._samples_count_pill.setText(f"{row_count} {'row' if row_count == 1 else 'rows'}")
        self._set_status(f"Loaded {row_count} samples.", "active")

    def _collect_samples(self) -> list[QueueSample]:
        rows: list[QueueSample] = []
        for row in range(self.samples.rowCount()):
            try:
                hole = int(self.samples.item(row, 0).text())
                sample = (self.samples.item(row, 1).text() if self.samples.item(row, 1) else "").strip()
                file_id = (self.samples.item(row, 2).text() if self.samples.item(row, 2) else "").strip()
                do_up = self.samples.item(row, 3).checkState() == QtCore.Qt.CheckState.Checked
                do_both = self.samples.item(row, 4).checkState() == QtCore.Qt.CheckState.Checked
                step_count = int(
                    (self.samples.item(row, 5).text() if self.samples.item(row, 5) else "1").strip() or "1"
                )
            except Exception:
                continue
            if sample:
                rows.append(
                    QueueSample(
                        sample_name=sample,
                        file_id=file_id,
                        hole=hole,
                        do_up=do_up,
                        do_both=do_both,
                        measurement_step_count=step_count,
                    )
                )
        return rows

    def _compile_queue(self) -> None:
        samples = self._collect_samples()
        if not samples:
            self._set_status("No valid sample rows to compile.", "warning")
            QtWidgets.QMessageBox.warning(self, "Compile Queue", "No valid sample rows to compile.")
            return

        options = QueueOptions(
            ascending=self.opt_ascending.isChecked(),
            load_return=self.opt_load_return.isChecked(),
            do_return=self.opt_do_return.isChecked(),
            repeat_holder=self.opt_repeat_holder.isChecked(),
            samples_between_holder=int(self.samples_between_holder.value()),
            use_xy_table=self.opt_xy.isChecked(),
        )
        queue = compile_queue(samples, options)
        self._compiled_queue = queue

        mono_font = QtGui.QFont("Consolas")
        mono_font.setStyleHint(QtGui.QFont.StyleHint.Monospace)
        self.queue.setRowCount(0)
        for idx, cmd in enumerate(queue, start=1):
            row = self.queue.rowCount()
            self.queue.insertRow(row)

            idx_item = QtWidgets.QTableWidgetItem(str(idx))
            idx_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            idx_item.setFont(mono_font)
            self.queue.setItem(row, 0, idx_item)

            cmd_item = QtWidgets.QTableWidgetItem(cmd.command_type)
            self._style_command_item(cmd_item, cmd.command_type)
            self.queue.setItem(row, 1, cmd_item)

            hole_item = QtWidgets.QTableWidgetItem(str(cmd.hole))
            hole_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            hole_item.setFont(mono_font)
            if cmd.hole <= 0:
                hole_item.setForeground(QtGui.QBrush(QtGui.QColor("#7d6e71")))
            self.queue.setItem(row, 2, hole_item)

            self.queue.setItem(row, 3, QtWidgets.QTableWidgetItem(cmd.file_id))
            self.queue.setItem(row, 4, QtWidgets.QTableWidgetItem(cmd.sample_name))

        cmd_count = len(queue)
        self._append(f"Compiled queue with {cmd_count} commands from {len(samples)} samples.")
        count_label = f"{cmd_count} {'command' if cmd_count == 1 else 'commands'}"
        self._metric_queue_val.setText(count_label)
        self._queue_count_pill.setText(count_label)
        counts = Counter(cmd.command_type for cmd in queue)
        parts = [
            f"{counts[name]} {name}"
            for name in ("InitUp", "Meas", "Holder", "Flip", "Goto")
            if counts.get(name)
        ]
        self._metric_queue_sub.setText(" · ".join(parts))
        self._queue_tile.setProperty("accent", "ready")
        _repolish(self._queue_tile)
        self._set_status(f"Compiled {cmd_count} commands from {len(samples)} samples.", "ready")

    def _save_queue_json(self) -> None:
        queue = getattr(self, "_compiled_queue", None)
        if not queue:
            self._set_status("Compile a queue before exporting JSON.", "warning")
            QtWidgets.QMessageBox.warning(self, "Export Queue", "Compile a queue first.")
            return

        out_dir = Path(self.output_dir.text().strip() or ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "compiled_queue.json"
        payload = [
            {
                "command_type": cmd.command_type,
                "hole": cmd.hole,
                "file_id": cmd.file_id,
                "sample_name": cmd.sample_name,
            }
            for cmd in queue
        ]
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._show_export(path)
        self._set_status(f"Exported {len(queue)} commands.", "ready")

    def _save_sam_copy(self) -> None:
        if not hasattr(self, "_sam_header"):
            self._set_status("Load a SAM file before saving a copy.", "warning")
            QtWidgets.QMessageBox.warning(self, "Save SAM", "Load a SAM file first.")
            return

        out_dir = Path(self.output_dir.text().strip() or ".")
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "updated_locality.sam"

        entries: list[CitSamEntry] = []
        for row in range(self.samples.rowCount()):
            specimen = (self.samples.item(row, 1).text() if self.samples.item(row, 1) else "").strip()
            if specimen:
                entries.append(CitSamEntry(specimen_name=specimen))

        header: CitSamHeader = self._sam_header
        write_cit_sam(path, header, entries, include_format_line=True)
        self._show_export(path)
        self._set_status(f"Saved SAM copy with {len(entries)} specimens.", "ready")

    def _show_export(self, path: Path) -> None:
        self._append(f"Wrote {path}")
        self._metric_export_val.setText(path.parent.name or str(path.parent))
        self._metric_export_val.setToolTip(str(path.parent))
        self._metric_export_sub.setText(f"Wrote {path.name}")


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    set_app_icon(app, _ICON_NAME, _ASSETS_DIR)
    window = MainWindow()
    set_app_icon(window, _ICON_NAME, _ASSETS_DIR)
    window.show()
    return app.exec()
