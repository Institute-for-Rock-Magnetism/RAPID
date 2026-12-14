from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys

from PySide6 import QtCore, QtGui, QtWidgets


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.paths import station_data_directory  # noqa: E402
from rapidpy_common.resources import asset_directory  # noqa: E402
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
)


_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_ICON_NAME = "system_shell_icon.png"
_SOURCE_ONLY_OWNERS = {"changer_xy_control", "updown_control"}

@dataclass(frozen=True)
class _PanelSpec:
    label: str
    app_dir: str
    executable: str
    hardware_tag: str
    summary: str
    icon_file: str


_PANEL_GROUPS: tuple[tuple[str, str, tuple[_PanelSpec, ...]], ...] = (
    (
        "DIAGNOSTICS & FIELD MEASUREMENT",
        "Serial discovery, field and susceptibility readings, and SQUID logging",
        (
            _PanelSpec(
                label="COM Port Mapper",
                app_dir="com_port_mapper",
                executable="RapidPyCOMMapper.exe",
                hardware_tag="Serial · ADwin",
                summary="Sweep Windows COM adapters, detect RAPID devices, and verify ADwin liveness.",
                icon_file="com_port_mapper_icon.png",
            ),
            _PanelSpec(
                label="Gaussmeter Control",
                app_dir="gaussmeter_control",
                executable="RapidPy_Gaussmeter.exe",
                hardware_tag="908A · gm0.dll",
                summary="Operate the 908A gaussmeter via gm0.dll for live magnetic field measurements.",
                icon_file="gaussmeter_icon.png",
            ),
            _PanelSpec(
                label="VRM Logger",
                app_dir="vrm_logger",
                executable="RapidPyVRM.exe",
                hardware_tag="SQUID · Live Plot",
                summary="Record viscous remanent magnetization series with live SQUID channel plots.",
                icon_file="vrm_icon.png",
            ),
            _PanelSpec(
                label="Susceptibility Meter",
                app_dir="susceptibility_meter",
                executable="RapidPySusceptibilityMeter.exe",
                hardware_tag="Bartington MS2 · RS-232",
                summary="Measure and log susceptibility with a Bartington MS2 and MS2B sensor.",
                icon_file="susceptibility_meter.png",
            ),
        ),
    ),
    (
        "AF DEMAGNETIZATION & TUNING",
        "ADwin alternating-field coil ramp tuning and peak-clipping diagnostics",
        (
            _PanelSpec(
                label="AF Tuner",
                app_dir="af_tuner",
                executable="RapidPyAFTuner.exe",
                hardware_tag="ADwin AF · Ramp",
                summary="Tune AF coil ramp parameters, inspect waveforms, and verify field targets.",
                icon_file="af_tuner_icon.png",
            ),
            _PanelSpec(
                label="AF Clip Test",
                app_dir="af_clip_test",
                executable="RapidPyAFClipTest.exe",
                hardware_tag="ADwin AF · Limits",
                summary="Check AF amplifier headroom and ramp clipping limits before sample demag.",
                icon_file="af_clip_test_icon.png",
            ),
        ),
    ),
    (
        "STAGE & MOTOR CONTROL",
        "XY sample changer, vertical lift axis, and general Quicksilver DC motors",
        (
            _PanelSpec(
                label="XYZ Control",
                app_dir="xyz_control",
                executable="RapidPyXYZ.exe",
                hardware_tag="XY · Lift · Turn",
                summary="Track tray and lift positions and confirm manual moves. Bench-untested.",
                icon_file="xyz_control_icon.png",
            ),
            _PanelSpec(
                label="DC Motor Control",
                app_dir="dc_motor_control",
                executable="RapidPyDCMotors.exe",
                hardware_tag="Quicksilver · DC",
                summary="Direct Quicksilver DC motor telemetry, limit switches, and axis testing.",
                icon_file="dc_motor_control_icon.png",
            ),
        ),
    ),
)


SYSTEM_SHELL_QSS = f"""
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.92), stop:1 rgba(255, 250, 248, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#brandMark {{
    background: transparent;
    border: none;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#summaryStrip {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.84), stop:1 rgba(255, 250, 247, 0.68));
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 14px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#metricTile {{
    background: rgba(255, 255, 255, 0.78);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-left: 3.5px solid rgba(122, 2, 25, 0.35);
    border-radius: 10px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#metricTile[accent="maroon"] {{
    border-left: 3.5px solid {GLASS.maroon};
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#metricTile[accent="gold"] {{
    border-left: 3.5px solid #c98a00;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#metricTile[accent="teal"] {{
    border-left: 3.5px solid {GLASS.teal};
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#metricKey {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 740;
    letter-spacing: 0.7px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#metricValue {{
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 15px;
    font-weight: 780;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#metricValue[emphasis="maroon"] {{
    color: {GLASS.maroon_dark};
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#metricSub {{
    color: {GLASS.muted};
    font-size: 10px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 252, 250, 0.72));
    border: 1px solid rgba(255, 255, 255, 0.95);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 15px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 249, 246, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-top-left-radius: 6px;
    border-bottom-left-radius: 6px;
    border-top-right-radius: 15px;
    border-bottom-right-radius: 15px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#categoryBand {{
    background: rgba(250, 244, 241, 0.56);
    border: 1px solid rgba(122, 2, 25, 0.11);
    border-radius: 12px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#panelTile {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.98), stop:1 rgba(253, 249, 247, 0.90));
    border: 1px solid rgba(122, 2, 25, 0.15);
    border-bottom-color: rgba(122, 2, 25, 0.24);
    border-radius: 11px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#panelTitle {{
    color: {GLASS.maroon_dark};
    font-size: 12.5px;
    font-weight: 760;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#panelSubtag {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 640;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#panelDesc {{
    color: #4a3d40;
    font-size: 10.5px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#tileDivider {{
    background: rgba(122, 2, 25, 0.10);
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QFrame#metaBox {{
    background: rgba(255, 255, 255, 0.62);
    border: 1px solid rgba(122, 2, 25, 0.11);
    border-radius: 10px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#panelPath {{
    color: {GLASS.muted};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 9.5px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#panelIcon {{
    background: rgba(255, 255, 255, 0.88);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 8px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#groupDesc {{
    color: {GLASS.muted};
    font-size: 10px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13.5px;
    font-weight: 760;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#subtitle,
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#metaPill {{
    background: rgba(122, 2, 25, 0.08);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 8px;
    padding: 2px 9px;
    color: {GLASS.maroon_dark};
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#metaKey {{
    color: {GLASS.muted};
    font-size: 10px;
    font-weight: 700;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#metaValue {{
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QLabel#scopeNote {{
    color: #4f4144;
    background: rgba(255, 251, 244, 0.84);
    border: 1px solid rgba(180, 120, 10, 0.24);
    border-left: 3px solid {GLASS.gold};
    border-radius: 9px;
    padding: 7px 10px;
    font-size: 10.5px;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QScrollArea#panelScroll,
QMainWindow#systemShellWindow QWidget#glassBackdrop QScrollArea#panelScroll > QWidget,
QMainWindow#systemShellWindow QWidget#glassBackdrop QScrollArea#panelScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QPushButton#accent {{
    min-height: 20px;
    padding: 4px 12px;
    border-radius: 8px;
    font-size: 11px;
    font-weight: 720;
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.82);
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QPushButton#accent:pressed {{
    background: {GLASS.maroon_dark};
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#systemShellWindow QWidget#glassBackdrop QPlainTextEdit#console {{
    background: #251a1e;
    color: #fff3d1;
    border-radius: 11px;
    border: 1px solid rgba(253, 181, 21, 0.34);
    padding: 8px 10px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
"""


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("systemShellWindow")
        self.setWindowTitle("RapidPy System Shell")
        self.setAccessibleName("RapidPy System Shell")
        self.resize(1280, 800)
        self.root = (station_data_directory() if getattr(sys, "frozen", False)
                     else Path(__file__).resolve().parents[2])
        self._build_ui()
        self.setStyleSheet(SYSTEM_SHELL_QSS)
        self._safety_timer = QtCore.QTimer(self)
        self._safety_timer.setInterval(2000)
        self._safety_timer.timeout.connect(self._show_pending_safety)

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        self._show_pending_safety()
        self._safety_timer.start()

    def hideEvent(self, event: QtGui.QHideEvent) -> None:
        self._safety_timer.stop()
        super().hideEvent(event)

    def _show_pending_safety(self):
        status = describe_pending("system_shell")
        self._safety_banner.show_status(status)
        app_id = status.owner.app_id
        # XYZ must never take ownership of an older panel's safety record.
        if app_id in _SOURCE_ONLY_OWNERS and getattr(sys, "frozen", False):
            self._safety_banner.label.setText(
                f"{status.message} This retired panel requires its original version or source checkout."
            )
            return None
        if app_id is not None:
            self._safety_banner.recover_button.setText(f"Open {APPS[app_id][0]}")
            self._safety_banner.recover_button.show()
        return app_id

    def _open_pending_app(self):
        app_id = self._show_pending_safety()
        if app_id is None:
            return
        for _, _, specs in _PANEL_GROUPS:
            for spec in specs:
                if spec.app_dir == app_id:
                    self._launch(app_id, spec.executable)
                    return
        if app_id in _SOURCE_ONLY_OWNERS:
            self._launch(app_id, "")  # Source checkout uses the original main.py.
            return
        recovery_executables = {
            "adwin_comms": "RapidPyADWin.exe",
            "rapid_main": "RapidPyMain.exe",
            "usb234_output_test": "RapidPyUSB234Test.exe",
        }
        executable = recovery_executables.get(app_id)
        if executable:
            self._launch(app_id, executable)

    @staticmethod
    def _make_card_header(eyebrow: str, title: str) -> QtWidgets.QVBoxLayout:
        text = QtWidgets.QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(1)
        eyebrow_lbl = QtWidgets.QLabel(eyebrow)
        eyebrow_lbl.setObjectName("sectionEyebrow")
        title_lbl = QtWidgets.QLabel(title)
        title_lbl.setObjectName("cardTitle")
        title_lbl.setWordWrap(True)
        text.addWidget(eyebrow_lbl)
        text.addWidget(title_lbl)
        return text

    @staticmethod
    def _make_metric_tile(
        key: str,
        value: str,
        subtext: str,
        *,
        accent: str = "",
        emphasis: str = "",
    ) -> QtWidgets.QFrame:
        tile = QtWidgets.QFrame()
        tile.setObjectName("metricTile")
        if accent:
            tile.setProperty("accent", accent)
        layout = QtWidgets.QVBoxLayout(tile)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(0)
        key_lbl = QtWidgets.QLabel(key)
        key_lbl.setObjectName("metricKey")
        key_lbl.setWordWrap(True)
        val_lbl = QtWidgets.QLabel(value)
        val_lbl.setObjectName("metricValue")
        if emphasis:
            val_lbl.setProperty("emphasis", emphasis)
        sub_lbl = QtWidgets.QLabel(subtext)
        sub_lbl.setObjectName("metricSub")
        sub_lbl.setWordWrap(True)
        layout.addWidget(key_lbl)
        layout.addWidget(val_lbl)
        layout.addWidget(sub_lbl)
        return tile

    def _build_panel_tile(self, spec: _PanelSpec) -> tuple[QtWidgets.QFrame, QtWidgets.QPushButton]:
        tile = QtWidgets.QFrame()
        tile.setObjectName("panelTile")
        tile.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )

        layout = QtWidgets.QVBoxLayout(tile)
        layout.setContentsMargins(10, 7, 10, 7)
        layout.setSpacing(5)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)

        icon_lbl = QtWidgets.QLabel()
        icon_lbl.setObjectName("panelIcon")
        icon_lbl.setFixedSize(32, 32)
        icon_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        if getattr(sys, "frozen", False):
            assets = asset_directory(f"{spec.app_dir}_assets", _ASSETS_DIR)
        else:
            assets = self.root / spec.app_dir / "assets"
        panel_icon = load_app_icon(spec.icon_file, assets)
        if not panel_icon.isNull():
            icon_lbl.setPixmap(panel_icon.pixmap(26, 26))
        top.addWidget(icon_lbl, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(0)
        title_lbl = QtWidgets.QLabel(spec.label)
        title_lbl.setObjectName("panelTitle")
        title_lbl.setWordWrap(True)
        tag_lbl = QtWidgets.QLabel(spec.hardware_tag)
        tag_lbl.setObjectName("panelSubtag")
        tag_lbl.setWordWrap(True)
        title_col.addWidget(title_lbl)
        title_col.addWidget(tag_lbl)
        top.addLayout(title_col, 1)

        layout.addLayout(top)

        desc_lbl = QtWidgets.QLabel(spec.summary)
        desc_lbl.setObjectName("panelDesc")
        desc_lbl.setWordWrap(True)
        desc_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop)
        layout.addWidget(desc_lbl, stretch=1)

        divider = QtWidgets.QFrame()
        divider.setObjectName("tileDivider")
        layout.addWidget(divider)

        footer = QtWidgets.QHBoxLayout()
        footer.setContentsMargins(0, 1, 0, 0)
        footer.setSpacing(6)

        entrypoint = self._launch_target(spec.app_dir, spec.executable)
        entrypoint_label = spec.executable if getattr(sys, "frozen", False) else f"{spec.app_dir}/main.py"
        path_lbl = QtWidgets.QLabel(entrypoint_label)
        path_lbl.setObjectName("panelPath")
        path_lbl.setMinimumWidth(0)
        path_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        path_lbl.setToolTip(str(entrypoint))
        footer.addWidget(path_lbl, stretch=1, alignment=QtCore.Qt.AlignmentFlag.AlignVCenter)

        btn = QtWidgets.QPushButton("Launch")
        btn.setObjectName("accent")
        btn.setMinimumWidth(76)
        btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn.setAccessibleName(f"Launch {spec.label}")
        btn.setAccessibleDescription(f"Launch {spec.label} standalone panel ({entrypoint_label})")
        btn.setToolTip(f"Open {spec.label} ({entrypoint_label})")
        btn.clicked.connect(lambda _checked=False: self._launch(spec.app_dir, spec.executable))
        footer.addWidget(btn, 0, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)

        layout.addLayout(footer)
        return tile, btn

    def _build_ui(self) -> None:
        workspace = QtWidgets.QWidget(self)
        root_layout = QtWidgets.QVBoxLayout(workspace)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(8)
        self._safety_banner = SafetyBanner(workspace)
        self._safety_banner.label.setWordWrap(True)
        self._safety_banner.recover_requested.connect(self._open_pending_app)
        root_layout.addWidget(self._safety_banner)

        # Launcher and runtime details
        summary_strip = QtWidgets.QFrame()
        summary_strip.setObjectName("summaryStrip")
        summary_layout = QtWidgets.QHBoxLayout(summary_strip)
        summary_layout.setContentsMargins(9, 6, 9, 6)
        summary_layout.setSpacing(9)

        py_version = f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        total_panels = sum(len(specs) for _, _, specs in _PANEL_GROUPS)
        panels_tile = self._make_metric_tile(
            "SUBSYSTEM PANELS",
            str(total_panels),
            "Converted standalone apps",
            accent="maroon",
            emphasis="maroon",
        )
        process_tile = self._make_metric_tile(
            "PROCESS MODE",
            "Standalone",
            "One subprocess per launch",
            accent="gold",
        )
        runtime_tile = self._make_metric_tile(
            "PYTHON RUNTIME",
            py_version,
            Path(sys.executable).name,
            accent="teal",
        )
        runtime_tile.setToolTip(f"Executable: {sys.executable}\nWorkspace: {self.root}")

        for tile in (panels_tile, process_tile, runtime_tile):
            summary_layout.addWidget(tile, stretch=1)
        apply_glass_shadow(summary_strip, blur=24, offset_y=5, alpha=26)
        root_layout.addWidget(summary_strip)

        # Main two-column workspace
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setHandleWidth(10)
        splitter.setChildrenCollapsible(False)

        # Left primary hero card: categorized subsystem launcher deck
        launcher_card = QtWidgets.QFrame()
        launcher_card.setObjectName("liveHeroCard")
        launcher_outer = QtWidgets.QVBoxLayout(launcher_card)
        launcher_outer.setContentsMargins(13, 9, 13, 10)
        launcher_outer.setSpacing(6)

        launcher_outer.addLayout(
            self._make_card_header("SUBSYSTEM LAUNCHER", "Converted Subsystem Panels")
        )

        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll_body = QtWidgets.QWidget()
        deck_layout = QtWidgets.QVBoxLayout(scroll_body)
        deck_layout.setContentsMargins(0, 0, 0, 0)
        deck_layout.setSpacing(7)

        launch_buttons: list[QtWidgets.QPushButton] = []
        for group_title, group_desc, specs in _PANEL_GROUPS:
            band = QtWidgets.QFrame()
            band.setObjectName("categoryBand")
            band_layout = QtWidgets.QVBoxLayout(band)
            band_layout.setContentsMargins(9, 6, 9, 8)
            band_layout.setSpacing(5)

            group_hdr = QtWidgets.QHBoxLayout()
            group_hdr.setContentsMargins(2, 0, 2, 0)
            group_hdr.setSpacing(8)
            eyebrow = QtWidgets.QLabel(group_title)
            eyebrow.setObjectName("sectionEyebrow")
            eyebrow.setWordWrap(True)
            desc = QtWidgets.QLabel(group_desc)
            desc.setObjectName("groupDesc")
            desc.setWordWrap(True)
            count_tag = QtWidgets.QLabel(f"{len(specs)} panels")
            count_tag.setObjectName("metaPill")
            group_hdr.addWidget(eyebrow)
            group_hdr.addWidget(desc, stretch=1)
            group_hdr.addWidget(count_tag, 0, QtCore.Qt.AlignmentFlag.AlignRight)
            band_layout.addLayout(group_hdr)

            row_grid = QtWidgets.QGridLayout()
            row_grid.setContentsMargins(0, 0, 0, 0)
            row_grid.setHorizontalSpacing(9)
            row_grid.setVerticalSpacing(6)
            for index, spec in enumerate(specs):
                tile, button = self._build_panel_tile(spec)
                launch_buttons.append(button)
                row, col = divmod(index, 3)
                row_grid.addWidget(tile, row, col)
                row_grid.setColumnStretch(col, 1)
            band_layout.addLayout(row_grid, stretch=1)
            deck_layout.addWidget(band)

        deck_layout.addStretch(1)
        scroll.setWidget(scroll_body)
        launcher_outer.addWidget(scroll, stretch=1)
        apply_glass_shadow(launcher_card, blur=28, offset_y=6, alpha=30)

        # Right column: safety & runtime context + activity console
        right_col = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right_col)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(10)

        info_card = QtWidgets.QFrame()
        info_card.setObjectName("card")
        info_layout = QtWidgets.QVBoxLayout(info_card)
        info_layout.setContentsMargins(14, 12, 14, 12)
        info_layout.setSpacing(8)
        info_layout.addLayout(
            self._make_card_header("LAUNCH ENVIRONMENT", "Workspace & Hardware Safety")
        )

        safety_note = QtWidgets.QLabel(
            "Each panel opens in its own process. Do not run two panels simultaneously "
            "against the same COM port, ADwin board, or USB DAQ device."
        )
        safety_note.setObjectName("scopeNote")
        safety_note.setWordWrap(True)
        info_layout.addWidget(safety_note)

        meta_box = QtWidgets.QFrame()
        meta_box.setObjectName("metaBox")
        meta_grid = QtWidgets.QGridLayout(meta_box)
        meta_grid.setContentsMargins(10, 8, 10, 8)
        meta_grid.setHorizontalSpacing(10)
        meta_grid.setVerticalSpacing(5)
        meta_grid.setColumnStretch(1, 1)

        meta_rows = (
            ("Workspace", str(self.root), str(self.root)),
            ("Interpreter", Path(sys.executable).name, sys.executable),
        )
        for row_idx, (key, value, tooltip) in enumerate(meta_rows):
            k_lbl = QtWidgets.QLabel(key)
            k_lbl.setObjectName("metaKey")
            v_lbl = QtWidgets.QLabel(value)
            v_lbl.setObjectName("metaValue")
            v_lbl.setWordWrap(True)
            v_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
            v_lbl.setToolTip(tooltip)
            v_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            meta_grid.addWidget(k_lbl, row_idx, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            meta_grid.addWidget(v_lbl, row_idx, 1)
        info_layout.addWidget(meta_box)
        apply_glass_shadow(info_card, blur=24, offset_y=5, alpha=26)
        right_layout.addWidget(info_card)

        console_card = QtWidgets.QFrame()
        console_card.setObjectName("card")
        console_layout = QtWidgets.QVBoxLayout(console_card)
        console_layout.setContentsMargins(14, 12, 14, 12)
        console_layout.setSpacing(8)

        console_layout.addLayout(
            self._make_card_header("ACTIVITY LOG", "Launch Console")
        )

        self.console = QtWidgets.QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setObjectName("console")
        self.console.setAccessibleName("Launch console")
        self.console.setAccessibleDescription("Read-only log of launched subsystem panels and entrypoint notices")
        self.console.setPlaceholderText("Launch events and missing-entrypoint notices will appear here.")
        console_pal = self.console.palette()
        console_pal.setColor(QtGui.QPalette.ColorRole.PlaceholderText, QtGui.QColor("#c8b6ad"))
        self.console.setPalette(console_pal)
        console_layout.addWidget(self.console, stretch=1)
        apply_glass_shadow(console_card, blur=24, offset_y=5, alpha=26)
        right_layout.addWidget(console_card, stretch=1)

        splitter.addWidget(launcher_card)
        splitter.addWidget(right_col)
        splitter.setStretchFactor(0, 7)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([880, 360])
        root_layout.addWidget(splitter, stretch=1)

        header = install_glass_shell(
            self,
            workspace,
            title="Integrated Operator Shell",
            subtitle="Launch converted RAPID subsystem control panels with one click",
            badge="OPERATOR SHELL",
            margins=12,
        )
        header.title_label.setWordWrap(True)
        header.status_chip.hide()
        icon = load_app_icon(_ICON_NAME, _ASSETS_DIR)
        if not icon.isNull():
            brand = QtWidgets.QLabel()
            brand.setObjectName("brandMark")
            brand.setPixmap(icon.pixmap(36, 36))
            brand.setFixedSize(36, 36)
            header_layout = header.layout()
            if isinstance(header_layout, QtWidgets.QHBoxLayout):
                header_layout.insertWidget(0, brand, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        # Keep launcher keyboard navigation in panel order.
        for previous_btn, next_btn in zip(launch_buttons, launch_buttons[1:]):
            self.setTabOrder(previous_btn, next_btn)
        self.setTabOrder(launch_buttons[-1], self.console)

    def _launch_target(self, app: str, exe: str) -> Path:
        if getattr(sys, "frozen", False):
            # The runtime hook already pinned this path to the active build.
            return Path(sys.executable).with_name(exe)
        return self.root / app / "main.py"

    def _launch(self, app: str, exe: str) -> None:
        target = self._launch_target(app, exe)
        name = APPS.get(app, (app.replace("_", " ").title(),))[0]
        if not target.is_file():
            self._show_launch_failure(f"Could not find {name}. Check that it is installed at {target}.")
            return

        command = [str(target)] if getattr(sys, "frozen", False) else [sys.executable, str(target)]
        try:
            workspace = self.root if getattr(sys, "frozen", False) else target.parent
            subprocess.Popen(command, cwd=str(workspace))
        except OSError as exc:
            self._show_launch_failure(f"Could not open {name}. {exc}")
            return
        self.console.appendPlainText(f"Launched: {target}")

    def _show_launch_failure(self, message):
        self.console.appendPlainText(message)
        self.statusBar().showMessage(message)


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    set_app_icon(app, "system_shell_icon.png", assets_dir)
    window = MainWindow()
    set_app_icon(window, "system_shell_icon.png", assets_dir)
    window.show()
    return app.exec()
