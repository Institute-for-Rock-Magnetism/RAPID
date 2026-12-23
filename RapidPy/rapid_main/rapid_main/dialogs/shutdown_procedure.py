"""The checklist that settles a run which stopped, or was force-quit, before the station was shut down."""
from __future__ import annotations

from datetime import datetime

from PySide6 import QtCore, QtWidgets

CHECKS = (
    'The motors are powered on',
    'The control rod is empty',
    'Every specimen is accounted for, and none needs the vacuum to hold it',
    'The tray and work area are clear',
)
STEPS = ('stops the motors and checks that the field outputs are off',
         'raises the lift straight up to its top switch, if it is down',
         'switches the gripper valve and vacuum pump off')


def _started(state) -> str:
    try:
        return datetime.fromisoformat(state['started_at']).astimezone().strftime('%Y-%m-%d %H:%M')
    except (KeyError, TypeError, ValueError):
        return 'an unknown time'


class ShutdownProcedure(QtWidgets.QDialog):
    """``choice`` is 'shutdown' only after every check is ticked, 'leave' to quit as is, or 'cancel'."""

    def __init__(self, parent, state, *, quitting: bool = False, blocked: str = '') -> None:
        super().__init__(parent)
        self.choice = 'cancel'
        self.setWindowTitle('Shut down the interrupted run')
        self.setModal(True)
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(22, 18, 22, 16)
        column.setSpacing(9)

        def text(words: str, style: str = 'font-size: 13px;') -> QtWidgets.QLabel:
            label = QtWidgets.QLabel(words)
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setMinimumWidth(470)
            label.setStyleSheet(style)
            column.addWidget(label)
            return label

        text('A run stopped before the station was shut down', 'font-size: 17px; font-weight: 700; color: #7A0219;')
        text(f'The run started {_started(state)}. Until it is shut down, RAPID and the other instrument tools '
             'stay locked. Results already saved are kept.')
        text('1.  Check at the instrument, and tick each one', 'font-size: 13px; font-weight: 700;')
        self.checks = []
        for words in CHECKS:
            check = QtWidgets.QCheckBox(words)
            check.setMinimumHeight(26)
            check.setEnabled(not blocked)
            check.toggled.connect(self._refresh)
            column.addWidget(check)
            self.checks.append(check)
        text('2.  Press Shut Down Station. RAPID then', 'font-size: 13px; font-weight: 700;')
        text('\n'.join(f'•  {step}' for step in STEPS))
        text('The XY table does not move. Nothing moves until you press the button.')
        if blocked:
            text(blocked, 'font-size: 13px; font-weight: 700; color: #9A3412;')
        if quitting:
            text('Quitting without the shutdown leaves the lift, vacuum and motors as they are now. '
                 'RAPID asks again at the next sign-in.', 'font-size: 12px; color: #5F5154;')

        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        self.cancel_button = QtWidgets.QPushButton('Keep RAPID Open' if quitting else 'Later')
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.cancel_button)
        self.leave_button = None
        if quitting:
            self.leave_button = QtWidgets.QPushButton('Quit Without Shutdown')
            self.leave_button.clicked.connect(lambda: self._choose('leave'))
            row.addWidget(self.leave_button)
        self.shutdown_button = QtWidgets.QPushButton('Shut Down Station')
        self.shutdown_button.setObjectName('accent')
        self.shutdown_button.clicked.connect(lambda: self._choose('shutdown'))
        row.addWidget(self.shutdown_button)
        column.addSpacing(4)
        column.addLayout(row)
        for button in (self.cancel_button, self.leave_button, self.shutdown_button):
            if button is not None:
                button.setAutoDefault(False)  # Enter must not start motion or quit
        self.cancel_button.setDefault(True)
        self._refresh()

    def _refresh(self) -> None:
        ready = all(check.isEnabled() and check.isChecked() for check in self.checks)
        self.shutdown_button.setEnabled(ready)
        self.shutdown_button.setToolTip('' if ready else 'Tick every check first')

    def _choose(self, choice: str) -> None:
        self.choice = choice
        self.accept()

    @classmethod
    def ask(cls, parent, state, **options) -> str:
        dialog = cls(parent, state, **options)
        try:
            dialog.exec()
            return dialog.choice
        finally:
            dialog.deleteLater()
