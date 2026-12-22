"""VB6's homing question after sign-in (frmDCMotors.PromptUser_DoHomeXYStage, frmXYHoming)."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from rapid_main.dialogs.dc_motors import MotorCommandWorker
from rapid_main.dialogs.homing_scene import HomingLayout, HomingScene, HomingState

DONE_MS = 900   # the finished picture stays this long before the window closes itself


def ask_to_home(parent, xy_table: bool) -> bool:
    """Ask before anything moves. No is the default answer."""
    if xy_table:
        title = 'Warning: XY Stage Homing!'
        text = 'The XY stage needs to be homed to center, now.'
        steps = ('RAPID will home the Up/Down glass tube to the top limit switch before moving the XY stage. '
                 'If there are cables or other impediments in the way, the XY stage should NOT be homed.')
        question = 'Do you want to home the XY stage to the center position, now?'
    else:
        title = 'Warning: Vertical Motor Homing!'
        text = 'The vertical motor needs to be homed to the top, now.'
        steps = ('RAPID will home the Up/Down glass tube to the top limit switch. '
                 'If there is anything in the way, it should NOT be homed.')
        question = 'Do you want to home the vertical motor, now?'
    buttons = QtWidgets.QMessageBox.StandardButton
    answer = QtWidgets.QMessageBox.warning(
        parent, title,
        f'{text}\n\n{steps}\n\nAnswer Yes only if the glass tube is empty, its vacuum is off, '
        f'and you can reach the emergency stop.\n\n{question}',
        buttons.Yes | buttons.No, buttons.No)
    return answer == buttons.Yes


class StartupHomingDialog(QtWidgets.QDialog):
    """Homes as soon as it opens. Closes itself on success, stays open on a problem."""

    phase = QtCore.Signal(str)
    reading = QtCore.Signal(str, object)
    STEPS = (('lift', 'Raise the glass tube'), ('corner', 'Move the tray to its corner'),
             ('center', 'Center the tray under the tube'))
    MARKS = {'waiting': '○', 'active': '●', 'done': '✓', 'stopped': '■', 'failed': '!'}

    def __init__(self, parent=None, *, backend, layout=None):
        super().__init__(parent)
        self.setWindowTitle('Homing the Motors')
        self._backend, self._worker, self._thread = backend, None, None
        self.homed = self.stopped = False
        self.outcome = 'The motors were not homed.'
        self.state = HomingState(layout or HomingLayout())
        self.scene = HomingScene(self.state)
        self.steps = {}
        side = QtWidgets.QVBoxLayout()
        side.setSpacing(14)
        for step, title in self.STEPS if self.state.layout.tray else self.STEPS[:1]:
            label = self.steps[step] = QtWidgets.QLabel()
            label.setTextFormat(QtCore.Qt.TextFormat.RichText)
            label.setFixedWidth(250)
            side.addWidget(label)
        side.addStretch(1)
        note = QtWidgets.QLabel('The picture is to scale and follows the motor readings. They are approximate until the '
                                'switches are found. The dots show where the center hole has been.')
        note.setWordWrap(True)
        note.setFixedWidth(250)
        side.addWidget(note)
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(18)
        picture = QtWidgets.QVBoxLayout()
        picture.addWidget(self.scene)
        views = QtWidgets.QHBoxLayout()
        views.addWidget(QtWidgets.QLabel('View:'))
        for name in self.scene.VIEWS:
            button = QtWidgets.QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, name=name: self.scene.look(name))
            views.addWidget(button)
        views.addWidget(QtWidgets.QLabel('Drag to turn, scroll to zoom'))
        views.addStretch(1)
        picture.addLayout(views)
        top.addLayout(picture)
        top.addLayout(side)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        self.status = QtWidgets.QLabel('Opening the motor ports…')
        self.status.setWordWrap(True)
        self.button = QtWidgets.QPushButton('Stop')
        self.button.setToolTip('Stops the motors where they are.')
        self.button.setAutoDefault(False)
        self.button.clicked.connect(self._button_clicked)
        layout.addWidget(self.status)
        layout.addWidget(self.button, alignment=QtCore.Qt.AlignmentFlag.AlignRight)
        self.phase.connect(self.status.setText)
        self.reading.connect(self._show_reading)
        self._show_steps()

    @QtCore.Slot(str, object)
    def _show_reading(self, what, value):
        self.state.track(what, value)
        self._show_steps()

    def _show_steps(self):
        for step, title in self.STEPS:
            if step in self.steps:
                progress = self.state.progress(step)
                name = f'<b>{title}</b>' if progress != 'waiting' else title
                self.steps[step].setText(f'{self.MARKS[progress]}&nbsp; {name}<br>'
                                         f'&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;{self.state.detail(step) or "&nbsp;"}')

    def showEvent(self, event):
        super().showEvent(event)
        if self._thread is None and not self.homed:
            self._start()

    def _start(self):
        backend, report, track = self._backend, self.phase.emit, self.reading.emit
        worker = MotorCommandWorker(backend, 'Homing',
                                    lambda: backend.home_station(report, empty_rod_confirmed=True, track=track))
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._succeeded)
        worker.failed.connect(self._failed)
        worker.settled.connect(worker.deleteLater)
        worker.settled.connect(thread.quit)
        thread.finished.connect(self._settled)
        self._worker, self._thread = worker, thread
        thread.start()

    @QtCore.Slot(str, object)
    def _succeeded(self, _label, _result):
        self.homed, self.outcome = True, 'The motors are homed.'

    @QtCore.Slot(str, str)
    def _failed(self, _label, message):
        self.outcome = f'Homing stopped. {message}'

    @QtCore.Slot()
    def _settled(self):
        self._thread.wait()
        self._worker = None
        if self.homed:
            self.state.finish()
            self._show_steps()
            self.status.setText(self.outcome)
            self.button.setEnabled(False)
            QtCore.QTimer.singleShot(DONE_MS, self, self.accept)
            return
        self.state.end('stopped' if self.stopped else 'failed')
        self._show_steps()
        self.status.setText(self.outcome)
        self.button.setText('Close')
        self.button.setToolTip('')
        self.button.setEnabled(True)

    def _button_clicked(self):
        if self._worker is None:
            self.accept() if self.homed else self.reject()
            return
        self.stopped = True
        self._worker.stop()
        self.button.setEnabled(False)
        self.status.setText('Stopping…')

    def reject(self):
        """Esc and the window's X stop the motors first, and close nothing until they have stopped."""
        if self._worker is not None:
            self._button_clicked()
            return
        super().reject()

    def closeEvent(self, event):
        if self._worker is not None:
            self._button_clicked()
            event.ignore()
            return
        super().closeEvent(event)
