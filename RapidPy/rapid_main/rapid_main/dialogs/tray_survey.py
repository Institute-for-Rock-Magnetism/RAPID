"""Touch every tray cup with the empty glass tube and map the cup floors."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import time

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.diagnostic_services import DCMotorBackendAdapter
from rapid_main.dialogs.dc_motors import MotorCommandWorker
from rapid_main.glass_theme import TOKENS
from rapid_main.tray_survey import (
    SimulatedTray, SurveyFiles, SurveySettings, TraySurvey, format_cups, parse_cups, summarize, trial_cups,
)
from rapidpy_common.sample_tray import tray_logical_position

LOW, LEVEL, HIGH = QtGui.QColor('#257de0'), QtGui.QColor('#efefef'), QtGui.QColor('#d93a3a')


def blend(value):
    """Blue below the median, grey at it, red above. ``value`` runs from -1 to 1."""
    end, part = (HIGH if value > 0 else LOW), min(1., abs(value))
    return QtGui.QColor(*(round(a + (b - a) * part) for a, b in
                          zip(LEVEL.getRgb()[:3], end.getRgb()[:3])))


class HeightView(QtWidgets.QWidget):
    """Shared data and hover text for the tray map and the cup-by-cup plot."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.heights, self.notes, self.scale_mm, self.current = {}, {}, .2, None
        self.setMouseTracking(True)

    def show_heights(self, heights, notes, scale_mm, current=None):
        self.heights, self.notes, self.scale_mm, self.current = heights, notes, scale_mm, current
        self.update()

    def points(self):
        return {}

    def mouseMoveEvent(self, event):
        near = min(self.points().items(), default=None,
                   key=lambda item: QtCore.QLineF(item[1], event.position()).length())
        if near and near[0] in self.notes and QtCore.QLineF(near[1], event.position()).length() < 22:
            QtWidgets.QToolTip.showText(event.globalPosition().toPoint(), self.notes[near[0]], self)
        else:
            QtWidgets.QToolTip.hideText()


class TrayMap(HeightView):
    """The tray in the layout XYZ Control uses, each cup coloured by its floor height."""

    def __init__(self, cups, parent=None):
        super().__init__(parent)
        self.cups = cups
        self.setMinimumSize(400, 400)
        self.setAccessibleName('Tray map of cup floor heights')

    def _layout(self):
        width, height = self.width() - 12, self.height() - 52
        logical = {cup: tray_logical_position(cup) for cup in range(1, 101)}
        columns, rows = (max(p[i] for p in logical.values()) + .5 for i in (0, 1))
        step = min(width / columns, height / rows)
        left, top = (self.width() - step * columns) / 2, 4 + (height - step * rows) / 2
        return {cup: QtCore.QPointF(left + x * step, top + y * step) for cup, (x, y) in logical.items()}, step

    def points(self):
        return self._layout()[0]

    def paintEvent(self, _event):
        points, step = self._layout()
        with QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            font = painter.font()
            font.setPixelSize(max(9, round(step * .3)))
            painter.setFont(font)
            radius = step * .42
            for cup, point in points.items():
                height = self.heights.get(cup)
                measured = height is not None
                colour = blend(height / self.scale_mm) if measured else QtGui.QColor(0, 0, 0, 0)
                painter.setBrush(colour)
                dash = QtCore.Qt.PenStyle.SolidLine if cup in self.cups else QtCore.Qt.PenStyle.DotLine
                painter.setPen(QtGui.QPen(QtGui.QColor(TOKENS.ink if cup == self.current else '#a79c9f'),
                                          3 if cup == self.current else 1, dash))
                painter.drawEllipse(point, radius, radius)
                dark = measured and colour.lightness() < 150
                painter.setPen(QtGui.QColor('#ffffff' if dark else TOKENS.ink if measured else TOKENS.muted))
                text = str(cup) if cup in self.cups else 'hole' if cup == 46 else '–'
                if cup in self.notes and not measured:
                    text = f'{cup}?'
                painter.drawText(QtCore.QRectF(point.x() - radius, point.y() - radius, 2 * radius, 2 * radius),
                                 QtCore.Qt.AlignmentFlag.AlignCenter, text)
            bar = QtCore.QRectF(self.width() / 2 - 110, self.height() - 36, 220, 10)
            gradient = QtGui.QLinearGradient(bar.topLeft(), bar.topRight())
            for stop, value in ((0, -1), (.5, 0), (1, 1)):
                gradient.setColorAt(stop, blend(value))
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(gradient)
            painter.drawRoundedRect(bar, 4, 4)
            painter.setPen(QtGui.QColor(TOKENS.muted))
            font.setPixelSize(11)
            painter.setFont(font)
            for x, text in ((bar.left(), f'{self.scale_mm:.2f} mm lower'), (bar.center().x(), 'median'),
                            (bar.right(), f'{self.scale_mm:.2f} mm higher')):
                painter.drawText(QtCore.QRectF(x - 60, bar.bottom() + 3, 120, 18),
                                 QtCore.Qt.AlignmentFlag.AlignCenter, text)


class CupPlot(HeightView):
    """Floor height against cup number."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(170)
        self.setAccessibleName('Cup floor height by cup number')

    def _frame(self):
        return QtCore.QRectF(52, 24, max(10, self.width() - 64), max(10, self.height() - 60))

    def points(self):
        frame = self._frame()
        return {cup: QtCore.QPointF(frame.left() + cup / 101 * frame.width(),
                                    frame.center().y() - height / (1.15 * self.scale_mm) * frame.height() / 2)
                for cup, height in self.heights.items()}

    def paintEvent(self, _event):
        frame = self._frame()
        with QtGui.QPainter(self) as painter:
            painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            font = painter.font()
            font.setPixelSize(11)
            painter.setFont(font)
            align = QtCore.Qt.AlignmentFlag
            painter.setPen(QtGui.QColor(TOKENS.muted))
            painter.drawText(QtCore.QRectF(0, 0, self.width(), 18), align.AlignLeft, 'Height from the median, mm')
            painter.drawText(QtCore.QRectF(frame.left(), frame.bottom() + 18, frame.width(), 16), align.AlignCenter, 'Cup')
            for value in (-self.scale_mm, 0, self.scale_mm):
                y = frame.center().y() - value / (1.15 * self.scale_mm) * frame.height() / 2
                painter.setPen(QtGui.QPen(QtGui.QColor('#b8adb0' if value == 0 else '#e2dcde'), 1))
                painter.drawLine(QtCore.QPointF(frame.left(), y), QtCore.QPointF(frame.right(), y))
                painter.setPen(QtGui.QColor(TOKENS.muted))
                painter.drawText(QtCore.QRectF(0, y - 8, frame.left() - 6, 16),
                                 align.AlignRight | align.AlignVCenter, f'{value:+.2f}' if value else '0')
            for cup in (1, 20, 40, 60, 80, 100):
                x = frame.left() + cup / 101 * frame.width()
                painter.drawText(QtCore.QRectF(x - 20, frame.bottom() + 3, 40, 15), align.AlignCenter, str(cup))
            painter.setPen(QtGui.QPen(QtGui.QColor('#ffffff'), 1))
            for cup, point in self.points().items():
                painter.setBrush(QtGui.QColor(TOKENS.maroon))
                painter.drawEllipse(point, 4, 4)


class TraySurveyDialog(QtWidgets.QDialog):
    measured = QtCore.Signal(object)

    def __init__(self, parent=None, *, backend, config, blocked=''):
        super().__init__(parent)
        self.setWindowTitle('Tray Survey')
        self.resize(1080, 720)
        self._backend, self._config = backend, config
        self._survey = self._worker = self._thread = self._files = None
        self._close_when_done = False
        self._hardware = isinstance(backend, DCMotorBackendAdapter)
        self._counts_per_cm = abs(config.motor_station.lift_counts_per_cm or 961)
        self._positions, self._problem = {}, str(blocked or '')
        if self._hardware and not self._problem:
            try:
                self._positions = backend.check_tray_survey()
            except Exception as exc:
                self._problem = str(exc)
        elif not self._problem and getattr(backend, 'simulated', False) is True:
            table = {int(cup): tuple(xy) for cup, xy in (config.motor_station.xy_positions or {}).items()}
            self._positions = {cup: table.get(cup, tuple(round(1000 * v) for v in tray_logical_position(cup)))
                               for cup in range(1, 101) if cup != 46}
        elif not self._problem:
            self._problem = 'The motors are unavailable. Check the station settings.'
        self._build()
        self.measured.connect(self._add_reading)
        self._readings, self._started = [], 0.
        self._set_running(False)
        self._say(self._problem or ('No-Comm mode: results are simulated and nothing moves.' if not self._hardware
                                    else 'Start with five cups, then survey the whole tray.'))

    def _build(self):
        layout = QtWidgets.QVBoxLayout(self)
        intro = QtWidgets.QLabel('RAPID lowers the empty glass tube into each cup until the lift motor feels the tray, '
                                 'and records the height. The tray and the tube must be empty.')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        row = QtWidgets.QHBoxLayout()
        layout.addLayout(row)
        self.cups_edit = QtWidgets.QLineEdit()
        self.cups_edit.setAccessibleName('Cups to survey')
        self.cups_edit.setPlaceholderText('Cups, e.g. 1-10, 45')
        self.trial_button = QtWidgets.QPushButton('Try Five Cups')
        self.all_button = QtWidgets.QPushButton('All Cups')
        self.depth_spin = QtWidgets.QDoubleSpinBox()
        self.depth_spin.setRange(2., min(10., 10000 / self._counts_per_cm))
        self.depth_spin.setSingleStep(.5)
        self.depth_spin.setValue(5.)
        self.depth_spin.setSuffix(' mm')
        self.depth_spin.setToolTip('How far below the pickup height (SampleBottom) to look for the tray.')
        for widget, stretch in ((QtWidgets.QLabel('Cups'), 0), (self.cups_edit, 1), (self.trial_button, 0),
                                (self.all_button, 0), (QtWidgets.QLabel('Search below pickup height'), 0),
                                (self.depth_spin, 0)):
            row.addWidget(widget, stretch)
        if self._positions:
            self.cups_edit.setText(format_cups(trial_cups(self._positions)))
        self.trial_button.clicked.connect(lambda: self.cups_edit.setText(format_cups(trial_cups(self._positions))))
        self.all_button.clicked.connect(lambda: self.cups_edit.setText(format_cups(sorted(self._positions))))

        buttons = QtWidgets.QHBoxLayout()
        layout.addLayout(buttons)
        self.start_button = QtWidgets.QPushButton('Start Survey')
        self.after_button = QtWidgets.QPushButton('Stop After This Cup')
        self.stop_button = QtWidgets.QPushButton('Stop Now')
        self.stop_button.setToolTip('Stops the motors where they are. Use Raise Lift to Top afterwards.')
        self.raise_button = QtWidgets.QPushButton('Raise Lift to Top')
        self.folder_button = QtWidgets.QPushButton('Open Results Folder')
        for button, action in ((self.start_button, self._start), (self.after_button, self._stop_after),
                               (self.stop_button, self._stop), (self.raise_button, self._raise_lift),
                               (self.folder_button, self._open_folder)):
            button.setAutoDefault(False)
            button.clicked.connect(action)
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        body = QtWidgets.QHBoxLayout()
        layout.addLayout(body, 1)
        self.map = TrayMap(self._positions)
        body.addWidget(self.map, 5)
        side = QtWidgets.QVBoxLayout()
        body.addLayout(side, 6)
        self.summary = QtWidgets.QLabel('No cups measured yet.')
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.summary)
        self.plot = CupPlot()
        side.addWidget(self.plot, 2)
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['Cup', 'Floor, counts', 'From median, mm', 'Repeat, counts', 'Found by'])
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        side.addWidget(self.table, 3)

    def _say(self, text):
        self.status.setText(text)

    def _set_running(self, running):
        ready = not running and not self._problem
        for widget in (self.start_button, self.cups_edit, self.trial_button, self.all_button, self.depth_spin):
            widget.setEnabled(ready)
        self.after_button.setEnabled(running and self._survey is not None)
        self.stop_button.setEnabled(running)
        self.raise_button.setEnabled(ready and self._hardware)
        self.folder_button.setEnabled(self._files is not None)

    def _start(self):
        if self._thread is not None:
            return
        try:
            cups = parse_cups(self.cups_edit.text(), self._positions)
            settings = SurveySettings(search_below=min(1000, round(self.depth_spin.value() / 10 * self._counts_per_cm)))
        except ValueError as exc:
            self._say(str(exc))
            return
        operator = str(self._config.general.operator or '').strip()
        if self._hardware:
            if not operator:
                self._say('Sign in before moving the motors.')
                return
            buttons = QtWidgets.QMessageBox.StandardButton
            answer = QtWidgets.QMessageBox.question(self, 'Survey the tray',
                f'RAPID will home the lift, X and Y, then lower the glass tube into {len(cups)} '
                f'cup{"s" if len(cups) != 1 else ""}.\n\nConfirm that:\n'
                '• every cup is empty\n• the glass tube is empty and the vacuum is off\n'
                '• the work area is clear and you can reach the emergency stop\n\nStart?',
                buttons.Yes | buttons.No, buttons.No)
            if answer != buttons.Yes:
                return
        station = _Station(self._backend) if self._hardware else SimulatedTray(
            self._positions, self._config.motion.sample_bottom or -5000)
        motion = self._config.motion
        folder = Path(self._config.general.data_dir or Path.home() / 'RAPID_data').expanduser()
        if not self._hardware:
            folder /= 'SIMULATED'  # practice stays out of the survey archive
        try:
            self._files = SurveyFiles(folder, dict(operator=operator, simulated=not self._hardware, cups=cups,
                settings=asdict(settings), counts_per_cm=self._counts_per_cm,
                sample_bottom=motion.sample_bottom, sample_top=motion.sample_top))
        except OSError as exc:
            self._say(f'The results folder could not be created. {exc}')
            return
        self._readings, self._cups, self._started = [], cups, time.monotonic()
        self._survey = survey = TraySurvey(station, self._positions, cups, settings, self._files,
            counts_per_cm=self._counts_per_cm, pause=None if self._hardware else lambda: time.sleep(.02))
        self.table.setRowCount(0)
        self._redraw()

        def run():
            return survey.run(cancelled=worker.stopped, report=self.measured.emit)

        worker = self._run_worker('Survey', run)
        self._say('Homing the lift, then X and Y…' if self._hardware else 'Simulated survey running…')

    def _run_worker(self, label, action):
        worker = _Worker(self._backend, label, action)
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._succeeded)
        worker.failed.connect(self._failed)
        worker.settled.connect(worker.deleteLater)
        worker.settled.connect(thread.quit)
        thread.finished.connect(self._settled)
        self._worker, self._thread = worker, thread
        self._set_running(True)
        thread.start()
        return worker

    def _raise_lift(self):
        if self._thread is not None:
            return
        self._survey = None
        station = _Station(self._backend)
        self._run_worker('Raise lift', station.raise_lift)
        self._say('Raising the lift…')

    def _stop_after(self):
        if self._survey is not None:
            self._survey.finish_early = True
            self.after_button.setEnabled(False)
            self._say('Stopping after this cup.')

    def _stop(self):
        if self._worker is not None:
            self._worker.stop()
            self._say('Stopping…')

    @QtCore.Slot(object)
    def _add_reading(self, reading):
        self._readings.append(reading)
        self._redraw()
        done, total = len(self._readings), len(self._cups) + (len(self._cups) > 1)
        left = (time.monotonic() - self._started) / done * (total - done)
        self._say(f'{"" if self._hardware else "Simulated. "}Cup {reading.cup} done, {done} of {total}. '
                  + (f'About {max(1, round(left / 60))} min left.' if left > 30 else ''))

    def _redraw(self):
        summary = summarize(self._readings, self._positions)
        first = {}
        for reading in self._readings:
            first.setdefault(reading.cup, reading)
        mm = 10 / self._counts_per_cm
        middle = summary.median_counts if summary else 0
        heights = {cup: (reading.counts - middle) * mm for cup, reading in first.items() if reading.found}
        notes = {}
        for cup, reading in first.items():
            notes[cup] = (f'Cup {cup}: {reading.counts:,.0f} counts, {heights[cup]:+.2f} mm\nTouches agree within '
                          f'{reading.repeat} counts' if reading.found else f'Cup {cup}: the tray was not found')
        scale = max([.2] + [abs(value) for value in heights.values()])
        current = self._readings[-1].cup if self._readings and self._thread is not None else None
        self.map.show_heights(heights, notes, scale, current)
        self.plot.show_heights(heights, notes, scale, current)
        for row in range(self.table.rowCount(), len(self._readings)):
            self.table.insertRow(row)
        found_by = {'torque': 'torque', 'stall': 'stopped, no torque rise', 'limit': 'not found'}
        for row, reading in enumerate(self._readings):
            worst = next((kind for kind in ('limit', 'stall') if any(t.contact == kind for t in reading.touches)), 'torque')
            values = [f'{reading.cup}' + (' (again)' if reading is not first[reading.cup] else ''),
                      f'{reading.counts:,.1f}' if reading.found else '–',
                      f'{(reading.counts - middle) * mm:+.3f}' if reading.found else '–',
                      str(reading.repeat) if reading.found else '–', found_by[worst]]
            for column, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row, column, item)
        if self._readings:
            self.table.scrollToBottom()
        self.summary.setText(self._describe(summary, mm) if self._readings else 'No cups measured yet.')

    def _describe(self, summary, mm):
        prefix = '' if self._hardware else 'Simulated. '
        if summary is None:
            return prefix + 'The tray was not found in any cup. Increase the search depth.'
        lines = [f'{prefix}Median floor {summary.median_counts:,.0f} counts in {summary.count} '
                 f'cup{"s" if summary.count != 1 else ""}. Highest to lowest {summary.range_counts * mm:.2f} mm '
                 f'({summary.range_counts:.0f} counts).']
        if summary.tilt_counts is not None:
            lines.append(f'Tilt across these cups {summary.tilt_counts * mm:.2f} mm. '
                         f'Typical distance from that plane {summary.off_plane_counts * mm:.2f} mm.')
        if summary.home_shift_counts is not None:
            lines.append(f'The first cup read {summary.home_shift_counts * mm:+.2f} mm at the end.')
        for cups, text in ((summary.outliers, 'Stand out from the rest'), (summary.not_found, 'Tray not found'),
                           (summary.uncertain, 'Stopped without a clear torque rise')):
            if cups:
                lines.append(f'{text}: {format_cups(sorted(cups))}.')
        return '\n'.join(lines)

    @QtCore.Slot(str, object)
    def _succeeded(self, label, result):
        if label == 'Raise lift':
            self._say('The lift is at the top.')
        elif result == 'stopped':
            self._say('Stopped after the last cup. The lift is at the top. ' + self._offer_rest())
        else:
            self._say(('' if self._hardware else 'Simulated. ') + f'Finished. Saved in {self._files.folder}')

    @QtCore.Slot(str, str)
    def _failed(self, label, message):
        rest = ' ' + self._offer_rest() if label == 'Survey' and self._readings else ''
        self._say(f'{label} stopped. {message}{"" if message.endswith((".", "!", "?")) else "."}{rest}')

    def _offer_rest(self):
        done = {reading.cup for reading in self._readings}
        rest = [cup for cup in self._cups if cup not in done]
        if rest:
            self.cups_edit.setText(format_cups(rest))
            return 'The cups still to do are filled in above.'
        return ''

    @QtCore.Slot()
    def _settled(self):
        if self._thread is not None:
            self._thread.wait()
            self._thread.deleteLater()
        self._thread = self._worker = None
        self._set_running(False)
        self._redraw()
        if self._close_when_done:
            self.close()

    def _open_folder(self):
        if self._files is not None:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self._files.folder)))

    def closeEvent(self, event):
        if self._thread is not None:
            self._close_when_done = True
            self._stop()
            event.ignore()
            return
        super().closeEvent(event)


class _Worker(MotorCommandWorker):
    def stopped(self):
        return self._stop_event.is_set()


class _Station:
    """The operator confirmed the empty tube, tray and vacuum before this exists."""

    def __init__(self, backend):
        self.backend = backend

    def start(self):
        self.backend.start_tray_survey(empty_rod_confirmed=True)

    def survey_cup(self, cup, settings, traces):
        return self.backend.survey_cup(cup, settings, traces)

    def finish(self):
        self.backend.finish_tray_survey()

    def raise_lift(self):
        try:
            self.backend.connect_for_survey()
            self.backend.home_to_top()
        finally:
            self.backend.finish_tray_survey()
