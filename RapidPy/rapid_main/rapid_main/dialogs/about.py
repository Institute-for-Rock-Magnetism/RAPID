from __future__ import annotations

import platform

from PySide6 import QtCore, QtGui, QtWidgets


def start_system_information() -> bool:
    if platform.system() != "Windows":
        return False
    executable = QtCore.QStandardPaths.findExecutable("msinfo32.exe")
    if not executable:
        return False
    started, _pid = QtCore.QProcess.startDetached(executable, [])
    return started


class AboutDialog(QtWidgets.QDialog):
    """About box — replaces VB6 frmAbout."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("glassDialog")
        self.setWindowTitle("About RAPID v4")
        self.setAccessibleName("About RAPID version 4")
        self.setMinimumWidth(340)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)
        self._build_ui()
        self.resize(360, 480)

    def _build_ui(self) -> None:
        vl = QtWidgets.QVBoxLayout(self)
        vl.setSpacing(0)
        vl.setContentsMargins(0, 0, 0, 0)

        # ── Header stripe ──────────────────────────────────────────────────
        header = QtWidgets.QFrame()
        header.setObjectName("dialogHero")
        header.setMinimumHeight(96)
        hero = QtWidgets.QHBoxLayout(header)
        hero.setContentsMargins(20, 12, 24, 12)
        hero.setSpacing(16)
        from rapid_main.branding import brand_label

        hero.addWidget(brand_label(72, header), 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        hl = QtWidgets.QVBoxLayout()
        hl.setContentsMargins(0, 0, 0, 0)
        hero.addLayout(hl, 1)

        title_lbl = QtWidgets.QLabel("RAPID v4")
        title_lbl.setObjectName("dialogHeroTitle")
        title_lbl.setAccessibleName("RAPID version 4")
        sub_lbl = QtWidgets.QLabel("Paleomagnetics Control System")
        sub_lbl.setObjectName("dialogHeroSubtitle")
        hl.addWidget(title_lbl)
        hl.addWidget(sub_lbl)
        vl.addWidget(header)

        # ── Body ───────────────────────────────────────────────────────────
        body = QtWidgets.QWidget()
        body.setObjectName("dialogBody")
        bl = QtWidgets.QVBoxLayout(body)
        bl.setContentsMargins(24, 20, 24, 16)
        bl.setSpacing(8)

        details = QtWidgets.QFormLayout()
        details.setSpacing(7)
        details.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        for key, val in [
            ("Version",      "4.0  (transition build)"),
            ("Runtime",      f"Python {platform.python_version()}  ·  Qt {QtCore.qVersion()}"),
            ("Institution",  "IRM — University of Minnesota"),
            ("License",      "GPLv3 open-source"),
            ("VB6 origin",   "RAPID v3 · Sourceforge"),
        ]:
            k = QtWidgets.QLabel(f"{key}:")
            k.setObjectName("metaKey")
            v = QtWidgets.QLabel(val)
            v.setObjectName("metaValue")
            v.setWordWrap(True)
            details.addRow(k, v)
        bl.addLayout(details)

        bl.addSpacing(8)
        desc = QtWidgets.QLabel(
            "Python rewrite of the RAPID palaeomagnetic instrument control system. "
            "Supports SQUID magnetometers, AF demagnetizers, DC motor sample changers, "
            "and ADwin field-control hardware. Staged module-by-module replacement of "
            "the original VB6 application."
        )
        desc.setWordWrap(True)
        desc.setObjectName("guidanceText")
        desc.setAccessibleName("RAPID application description")
        bl.addWidget(desc)
        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(body)
        scroll.setMinimumHeight(200)
        vl.addWidget(scroll)

        # ── Buttons ────────────────────────────────────────────────────────
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setContentsMargins(24, 4, 24, 18)

        self._github_btn = QtWidgets.QPushButton("GitHub ↗")
        self._github_btn.setAccessibleName("Open RAPID repository on GitHub")
        self._github_btn.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(
                QtCore.QUrl("https://github.com/Institute-for-Rock-Magnetism/RAPID")
            )
        )
        self._ok_btn = QtWidgets.QPushButton("OK")
        self._ok_btn.setObjectName("accent")
        self._ok_btn.setAccessibleName("Close About RAPID")
        self._ok_btn.setDefault(True)
        self._ok_btn.clicked.connect(self.accept)

        btn_row.addWidget(self._github_btn)
        if platform.system() == "Windows":
            system_info = QtWidgets.QPushButton("System Information")
            system_info.clicked.connect(self._open_system_information)
            btn_row.addWidget(system_info)
        btn_row.addStretch()
        btn_row.addWidget(self._ok_btn)
        vl.addLayout(btn_row)

    def _open_system_information(self) -> None:
        if not start_system_information():
            QtWidgets.QMessageBox.warning(self, "System Information", "Windows System Information is unavailable.")
