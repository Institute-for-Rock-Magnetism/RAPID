"""File > Data Sync: how often RAPID sends the data folder to GitHub."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from rapid_main.data_sync import DataSync, DataSyncError, SyncSettings, is_repository, remote_address


class DataSyncDialog(QtWidgets.QDialog):
    def __init__(self, parent, data_sync: DataSync, *, busy) -> None:
        super().__init__(parent)
        self.setObjectName("glassDialog")
        self.setWindowTitle("Data Sync")
        self.setMinimumWidth(480)
        self._sync, self._busy = data_sync, busy
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        title = QtWidgets.QLabel("Data sync")
        title.setObjectName("dialogTitle")
        note = QtWidgets.QLabel("RAPID commits new files in the data folder, pulls from GitHub, then pushes. "
                                "It waits while the instrument is busy.")
        note.setObjectName("guidanceText")
        note.setWordWrap(True)
        layout.addWidget(title)
        layout.addWidget(note)

        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(9)
        repository = is_repository(data_sync.folder)
        problem = "" if repository else ("Choose the data folder in Settings first." if data_sync.folder is None
                                         else "The data folder isn't a git repository yet.")
        settings, address = SyncSettings(), ""
        if repository:
            try:
                settings, address = data_sync.settings(), remote_address(data_sync.folder)
            except DataSyncError as exc:
                problem, repository = str(exc), False
        for label, text in (("Data folder", str(data_sync.folder or "Not set")), ("GitHub", address or "Not set")):
            value = QtWidgets.QLabel(text)
            value.setWordWrap(True)
            value.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(label, value)
        self.enabled = QtWidgets.QCheckBox("Sync automatically")
        self.enabled.setChecked(settings.enabled)
        self.minutes = QtWidgets.QSpinBox()
        self.minutes.setAccessibleName("Minutes between syncs")
        self.minutes.setRange(1, 1440)
        self.minutes.setValue(settings.minutes)
        self.minutes.setSuffix(" min")
        self.minutes.setKeyboardTracking(False)
        self.minutes.setEnabled(settings.enabled)
        form.addRow("", self.enabled)
        form.addRow("Every", self.minutes)
        layout.addLayout(form)

        self.status = QtWidgets.QLabel(problem or data_sync.last_message or "Not synced since RAPID started.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        row = QtWidgets.QHBoxLayout()
        self.now = QtWidgets.QPushButton("Sync Now")
        close = QtWidgets.QPushButton("Close")
        for button in (self.now, close):
            button.setAutoDefault(False)
        row.addStretch(1)
        row.addWidget(self.now)
        row.addWidget(close)
        layout.addLayout(row)
        self.enabled.setEnabled(repository)
        self.now.setEnabled(repository and not data_sync.running)

        self.enabled.toggled.connect(self._changed)
        self.minutes.valueChanged.connect(self._changed)
        self.now.clicked.connect(self._sync_now)
        close.clicked.connect(self.accept)
        data_sync.finished.connect(self._finished)

    def _changed(self, *_args) -> None:
        self.minutes.setEnabled(self.enabled.isChecked())
        try:
            self._sync.change(SyncSettings(self.enabled.isChecked(), self.minutes.value()))
        except DataSyncError as exc:
            self.status.setText(str(exc))

    def _sync_now(self) -> None:
        if self._busy():
            self.status.setText("The instrument is busy. Sync when it finishes.")
        elif self._sync.start():
            self.now.setEnabled(False)
            self.status.setText("Syncing…")

    def _finished(self, _ok: bool, message: str) -> None:
        self.now.setEnabled(True)
        self.status.setText(message)
