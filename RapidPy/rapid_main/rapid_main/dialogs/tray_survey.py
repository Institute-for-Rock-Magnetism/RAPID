"""Touch every tray cup with the empty glass tube and map the cup floors."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from statistics import median
import time

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.calibration_archive import run_folders
from rapid_main.diagnostic_services import DCMotorBackendAdapter
from rapid_main.dialogs.dc_motors import MotorCommandWorker
from rapid_main.glass_theme import TOKENS
from rapid_main.tray_survey import (
    CupFloor, SimulatedTray, SurveyFiles, SurveySettings, TraySurvey, format_cups, parse_cups,
    read_survey, saved_floors, summarize, tray_bottom, trial_cups,
)
from rapidpy_common.glass import style_glass_plot
from rapidpy_common.plots import pg
from rapidpy_common.sample_tray import tray_logical_position

logger = logging.getLogger(__name__)

LOW, LEVEL, HIGH = QtGui.QColor('#257de0'), QtGui.QColor('#efefef'), QtGui.QColor('#d93a3a')


def blend(value):
    """Blue below the median, grey at it, red above. ``value`` runs from -1 to 1."""
    end, part = (HIGH if value > 0 else LOW), min(1., abs(value))
    return QtGui.QColor(*(round(a + (b - a) * part) for a, b in
                          zip(LEVEL.getRgb()[:3], end.getRgb()[:3])))


def cup_note(floor, middle):
    lines = [f'Cup {floor.cup}']
    if floor.depth is None:
        lines.append('Floor not found.' if 'limit' in floor.contact else 'No floor reading.')
    else:
        lines.append(f'{floor.depth:.3f} mm below top')
        if middle is not None:
            difference = round(middle - floor.depth, 3)
            lines.append(f'{difference:+.3f} mm from median (+ higher)' if difference else 'At the median')
    if floor.touches:
        lines.append('Touches (counts)  ' + ', '.join(map(str, floor.touches)))
    if floor.repeat is not None:
        lines.append(f'Spread between touches  {floor.repeat} count{"s" if floor.repeat != 1 else ""}')
    if floor.contact:
        lines.append(f'Contact  {floor.contact}')
    offsets = [f'{axis} {value:+d}' for axis, value in (('X', floor.dx), ('Y', floor.dy)) if value is not None]
    if offsets:
        lines.append('From target (counts)  ' + ', '.join(offsets))
    return '\n'.join(lines)


class TrayMap(QtWidgets.QWidget):
    """The tray in the layout XYZ Control uses, each cup coloured by its floor height."""
    selected = QtCore.Signal(int)

    def __init__(self, cups, parent=None):
        super().__init__(parent)
        self.cups = cups
        self.excluded = ()
        self.heights, self.notes, self.scale_mm, self.current = {}, {}, .2, None
        self.setMouseTracking(True)
        self.setMinimumSize(400, 400)
        self.setAccessibleName('Tray map of cup floor heights')

    def show_heights(self, heights, notes, scale_mm, current=None, excluded=()):
        self.excluded = excluded
        self.heights, self.notes, self.scale_mm, self.current = heights, notes, scale_mm, current
        self.update()

    def _cup_at(self, pos):
        points, step = self._layout()
        for cup, point in points.items():
            if cup in self.notes and QtCore.QLineF(point, pos).length() <= step * .45:
                return cup
        return None

    def mouseMoveEvent(self, event):
        cup = self._cup_at(event.position())
        if cup is not None:
            QtWidgets.QToolTip.showText(event.globalPosition().toPoint(), self.notes[cup], self)
        else:
            QtWidgets.QToolTip.hideText()

    def mousePressEvent(self, event):
        cup = self._cup_at(event.position())
        if event.button() == QtCore.Qt.MouseButton.LeftButton and cup is not None:
            self.selected.emit(cup)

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
                measured = height is not None and cup not in self.excluded
                colour = blend(height / self.scale_mm) if measured else QtGui.QColor(0, 0, 0, 0)
                painter.setBrush(colour)
                dash = QtCore.Qt.PenStyle.SolidLine if cup in self.cups else QtCore.Qt.PenStyle.DotLine
                painter.setPen(QtGui.QPen(QtGui.QColor(TOKENS.ink if cup == self.current else '#a79c9f'),
                                          3 if cup == self.current else 1, dash))
                painter.drawEllipse(point, radius, radius)
                dark = measured and colour.lightness() < 150
                painter.setPen(QtGui.QColor('#ffffff' if dark else TOKENS.ink if measured else TOKENS.muted))
                text = str(cup) if cup in self.cups or measured else 'hole' if cup == 46 else '–'
                if cup in self.notes and height is None:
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


class _CupViewBox(pg.ViewBox):
    def mouseDragEvent(self, event, axis=None):
        if event.button() != QtCore.Qt.MouseButton.RightButton or axis is not None:
            return super().mouseDragEvent(event, axis)
        event.accept()
        start = event.buttonDownPos()
        if event.isFinish():
            self.rbScaleBox.hide()
            rect = QtCore.QRectF(start, event.pos()).normalized()
            if rect.width() > 2 and rect.height() > 2:
                self.showAxRect(self.childGroup.mapRectFromParent(rect), padding=0)
        else:
            self.updateScaleBox(start, event.pos())


class CupPlot(pg.PlotWidget):
    """Show depth increasing downwards, or height above the median increasing upwards."""
    selected = QtCore.Signal(int)
    toggled = QtCore.Signal(int)

    def __init__(self, parent=None):
        item = pg.PlotItem(viewBox=_CupViewBox())
        line = pg.InfiniteLine(angle=0, pen=pg.mkPen(TOKENS.muted, width=1))
        self.mean_line = pg.InfiniteLine(angle=0, pen=pg.mkPen(TOKENS.maroon, width=2))
        self.band = pg.LinearRegionItem(orientation='horizontal', movable=False,
                                        brush=(37, 125, 224, 26), pen=(37, 125, 224, 110))
        self.band.setZValue(-1)
        spots = pg.ScatterPlotItem(size=9, hoverable=True, hoverSize=14,
                                   hoverPen=pg.mkPen(TOKENS.maroon, width=2),
                                   tip=lambda x, y, data: self.notes[data])
        item.addItem(self.band)
        item.addItem(line)
        item.addItem(self.mean_line)
        item.addItem(spots)
        super().__init__(parent, plotItem=item)
        self.line, self.spots = line, spots
        self.setMinimumHeight(170)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName('Cup floor height by cup number')
        self.viewport().setAccessibleName(self.accessibleName())
        self.setAccessibleDescription('Use left and right arrows to select a cup. Press Home to fit.')
        self.setMenuEnabled(False)
        self.getViewBox().setMouseMode(pg.ViewBox.PanMode)
        self.getViewBox().sigRangeChangedManually.connect(self._manual)
        self.spots.sigClicked.connect(self._clicked)
        self.heights, self.notes, self.scale_mm, self.current = {}, {}, .2, None
        self.middle = None
        self.bottom, self.mm = tray_bottom({}), 1.
        self.set_difference(False)

    def _clicked(self, _item, points, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.toggled.emit(points[0].data())

    def keyPressEvent(self, event):
        key = QtCore.Qt.Key
        if event.key() == key.Key_Home:
            self.fit()
        elif event.key() in (key.Key_Left, key.Key_Right) and self.heights:
            cups = sorted(self.heights, reverse=event.key() == key.Key_Left)
            index = cups.index(self.current) + 1 if self.current in cups else 0
            cup = cups[index % len(cups)]
            self.selected.emit(cup)
            QtWidgets.QToolTip.showText(self.mapToGlobal(self.rect().center()), self.notes[cup], self)
        else:
            super().keyPressEvent(event)

    def _manual(self):
        self.auto_fit = False

    def fit(self):
        self.auto_fit = True
        center = 0 if self.difference else self.middle or 0
        radius = self.scale_mm * 1.15
        self.setRange(xRange=(-1, 102), yRange=(center - radius, center + radius), padding=0)

    def set_difference(self, difference):
        self.difference = difference
        self.getViewBox().invertY(not difference)
        label = 'Height from median (mm)' if difference else 'Floor (mm below top)'
        style_glass_plot(self, x_label='Cup', y_label=label)
        self.auto_fit = True
        self.show_heights(self.heights, self.notes, self.scale_mm, self.current, self.middle, self.bottom, self.mm)

    def show_heights(self, heights, notes, scale_mm, current, middle, bottom, mm):
        self.heights, self.notes, self.scale_mm, self.current = heights, notes, scale_mm, current
        self.bottom, self.mm = bottom, mm
        self.middle = middle
        self.line.setVisible(middle is not None)
        self.line.setValue(0 if self.difference else middle or 0)

        def ordinate(counts):
            return middle + counts * mm if self.difference else -counts * mm

        self.mean_line.setVisible(middle is not None and bottom.mean_counts is not None)
        self.band.setVisible(middle is not None and bottom.band_counts is not None)
        if middle is not None and bottom.mean_counts is not None:
            self.mean_line.setValue(ordinate(bottom.mean_counts))
        if middle is not None and bottom.band_counts is not None:
            self.band.setRegion(sorted(map(ordinate, bottom.band_counts)))
        self.spots.setData([dict(pos=(cup, height if self.difference else middle - height),
                                 brush=pg.mkBrush(None) if cup in bottom.cups_excluded else blend(height / scale_mm),
                                 data=cup)
                            for cup, height in heights.items()])
        self.select(current)
        if self.auto_fit:
            self.fit()

    def select(self, cup):
        self.current = cup
        normal, selected = pg.mkPen(TOKENS.muted), pg.mkPen(TOKENS.ink, width=3)
        self.spots.setPen([selected if number == cup else normal for number in self.heights])


class TraySurveyDialog(QtWidgets.QDialog):
    measured = QtCore.Signal(object)

    def __init__(self, parent=None, *, backend, config, blocked=''):
        super().__init__(parent)
        self.setWindowTitle('Tray Survey')
        self.resize(1080, 720)
        self._backend, self._config = backend, config
        self._owner = parent
        self._busy = getattr(parent, '_instrument_busy', None)
        self._toggled = set()
        self._floors, self._middle, self._current = {}, None, None
        self._bottom = tray_bottom({})
        self._root = Path(config.general.data_dir or Path.home() / 'RAPID_data').expanduser()
        self._selected = self._viewing = None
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
        self._reset_bottom()
        self._refresh_history()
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
        self.cups_edit.setMinimumWidth(self.cups_edit.sizeHint().width())
        self.cups_edit.setAccessibleName('Cups to survey')
        self.cups_edit.setPlaceholderText('Cups, e.g. 1-10, 45')
        self.trial_button = QtWidgets.QPushButton('Try Five Cups')
        self.all_button = QtWidgets.QPushButton('All Cups')
        self.depth_spin = QtWidgets.QDoubleSpinBox()
        self.depth_spin.setAccessibleName('Search below pickup height')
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
        self.folder_button = QtWidgets.QPushButton('Open folder')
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
        self.viewing = QtWidgets.QLabel()
        self.viewing.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.viewing.hide()
        layout.addWidget(self.viewing)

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
        self.map.selected.connect(self._toggle_cup)
        self.plot.toggled.connect(self._toggle_cup)
        self.plot.selected.connect(self._select)
        tools = QtWidgets.QHBoxLayout()
        self.difference = QtWidgets.QCheckBox('Difference from median (mm)')
        self.difference.setAccessibleName('Show difference from median in millimetres')
        self.difference.toggled.connect(self.plot.set_difference)
        self.fit_button = QtWidgets.QPushButton('Fit')
        self.fit_button.setAccessibleName('Fit all cups in the chart')
        self.fit_button.setAutoDefault(False)
        self.fit_button.clicked.connect(self.plot.fit)
        tools.addWidget(self.difference)
        tools.addStretch(1)
        tools.addWidget(self.fit_button)
        side.addLayout(tools)
        side.addWidget(self.plot, 2)
        self._build_bottom(side)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setAccessibleName('Tray survey results')
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['Cup', 'Floor, counts', 'From median, mm', 'Repeat, counts', 'Found by'])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tabs.addTab(self.table, 'Current survey')
        self.history = QtWidgets.QTableWidget(0, 6)
        self.history.setAccessibleName('Saved tray surveys')
        self.history.setHorizontalHeaderLabels(['Date and time', 'Operator', 'Found / asked',
                                                'Median (mm)', 'SD (mm)', 'Status'])
        self.history.horizontalHeaderItem(3).setToolTip('Median floor in mm below top')
        self.history.verticalHeader().hide()
        self.history.verticalHeader().setDefaultSectionSize(48)
        self.history.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.history.horizontalHeader().setStretchLastSection(True)
        self.history.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.history.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabs.addTab(self.history, 'History')
        self.tabs.currentChanged.connect(self._change_view)
        self.history.currentCellChanged.connect(self._show_history)
        self._history_timer = QtCore.QTimer(self)
        self._history_timer.timeout.connect(self._load_history)
        side.addWidget(self.tabs, 3)

    def _build_bottom(self, side):
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel('Tray bottom'))
        self.sigma = QtWidgets.QDoubleSpinBox()
        self.sigma.setAccessibleName('Tray bottom filter')
        self.sigma.setRange(.5, 5.)
        self.sigma.setDecimals(1)
        self.sigma.setSingleStep(.1)
        self.sigma.setSuffix(' σ')
        self.sigma.setValue(2.)
        self.sigma.setToolTip('The blue band uses all found cups. The dark red line is the mean of the kept cups.')
        self.sigma.valueChanged.connect(self._reset_bottom)
        self.reset_bottom = QtWidgets.QPushButton('Reset')
        self.reset_bottom.setAutoDefault(False)
        self.reset_bottom.clicked.connect(self._reset_bottom)
        self.set_bottom_button = QtWidgets.QPushButton('Set as tray bottom…')
        self.set_bottom_button.setAutoDefault(False)
        self.set_bottom_button.clicked.connect(self._set_bottom)
        for widget in (self.sigma, self.reset_bottom, self.set_bottom_button):
            widget.setMinimumWidth(widget.sizeHint().width())
        row.addWidget(self.sigma)
        row.addWidget(self.reset_bottom)
        row.addStretch(1)
        side.addLayout(row)
        self.bottom_summary = QtWidgets.QLabel()
        self.bottom_summary.setWordWrap(True)
        side.addWidget(self.bottom_summary)
        side.addWidget(self.set_bottom_button)  # its own line, so it is never squeezed
        self._bottom_timer = QtCore.QTimer(self)
        self._bottom_timer.timeout.connect(self._check_bottom)
        self._bottom_timer.start(500)

    def _refresh_history(self):
        self._history_timer.stop()
        self.history.setRowCount(0)
        self._saved = []
        runs = [(folder, practice) for practice, root in ((False, self._root), (True, self._root / 'SIMULATED'))
                for folder in run_folders(root, 'tray_survey')]
        self._pending = sorted(runs, key=lambda run: run[0].name)
        self._load_history()

    def _load_history(self):
        # Yield to the event loop between small batches, including on a slow data drive.
        for _ in range(min(4, len(self._pending))):
            survey = read_survey(*self._pending.pop())
            self._saved.append(survey)
            row = self.history.rowCount()
            self.history.insertRow(row)
            values = [survey.date.replace(' ', '\n'), (survey.operator or '–') + ('\nPractice' if survey.practice else ''),
                      f'{survey.found if survey.found is not None else "–"} / {survey.asked or "–"}',
                      f'{survey.median_mm:.3f}' if survey.median_mm is not None else '–',
                      f'{survey.sd_mm:.3f}' if survey.sd_mm is not None else '–', survey.status]
            for column, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                self.history.setItem(row, column, item)
        if self._pending:
            self._history_timer.start(1)
        else:
            self._history_timer.stop()

    def _change_view(self, index):
        self._toggled.clear()
        self.status.setVisible(not index)
        self.viewing.setVisible(bool(index))
        self._selected = None
        self.plot.auto_fit = True
        if index:
            if self.history.currentRow() < 0 and self._saved:
                self.history.setCurrentCell(0, 0)
            else:
                self._show_history()
        else:
            self._viewing = None
            self._redraw()
        self._set_running(self._running)

    def _show_history(self):
        if not self.tabs.currentIndex():
            return
        self._toggled.clear()
        row = self.history.currentRow()
        self._selected = None
        self.plot.auto_fit = True
        if row < 0:
            self._viewing = None
            self.viewing.setText('No saved surveys.')
            self.summary.clear()
            self._show_floors({}, None)
            return
        self._viewing = survey = self._saved[row]
        self.viewing.setText(f'Viewing {survey.date}{" · Practice" if survey.practice else ""}')
        floors = saved_floors(survey.folder, counts_per_cm=survey.counts_per_cm or self._counts_per_cm)
        self._show_floors(floors, survey.median_mm)
        lines = []
        if survey.median_mm is not None:
            spread = f' SD {survey.sd_mm:.3f} mm.' if survey.sd_mm is not None else ''
            lines.append(f'Median floor {survey.median_mm:.3f} mm below top.{spread}')
        else:
            lines.append('No floor depths saved.')
        if not floors or (survey.found is not None and len(self.plot.heights) < survey.found):
            lines.append('Some cup readings are missing.')
        for kind, label in (('limit', 'Tray not found'), ('stall', 'Stopped without a clear torque rise')):
            cups = [cup for cup, floor in floors.items() if kind in floor.contact]
            if cups:
                lines.append(f'{label}: {format_cups(sorted(cups))}.')
        self.summary.setText('\n'.join(lines))
        self.folder_button.setEnabled(True)

    def _say(self, text):
        self.status.setText(text)

    def _set_running(self, running):
        self._running = running
        self._check_bottom()
        self.tabs.setTabEnabled(1, not running)
        ready = not running and not self._problem and self.tabs.currentIndex() == 0
        for widget in (self.start_button, self.cups_edit, self.trial_button, self.all_button, self.depth_spin):
            widget.setEnabled(ready)
        self.after_button.setEnabled(running and self._survey is not None)
        self.stop_button.setEnabled(running)
        self.raise_button.setEnabled(ready and self._hardware)
        self.folder_button.setEnabled(self._viewing is not None if self.tabs.currentIndex() else self._files is not None)

    def _start(self):
        if self._thread is not None or self.tabs.currentIndex():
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
        folder = self._root
        if not self._hardware:
            folder /= 'SIMULATED'  # practice stays out of the survey archive
        try:
            self._files = SurveyFiles(folder, dict(operator=operator, simulated=not self._hardware, cups=cups,
                settings=asdict(settings), counts_per_cm=self._counts_per_cm,
                sample_bottom=motion.sample_bottom, sample_top=motion.sample_top))
        except OSError as exc:
            logger.warning('Could not create the tray survey folder: %s', exc)
            self._say(f'The results folder could not be created. {exc}')
            return
        self._readings, self._cups, self._started = [], cups, time.monotonic()
        self._toggled.clear()
        self._survey = survey = TraySurvey(station, self._positions, cups, settings, self._files,
            counts_per_cm=self._counts_per_cm, pause=None if self._hardware else lambda: time.sleep(.02))
        self.table.setRowCount(0)
        self._selected = None
        self.plot.auto_fit = True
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
        if self._thread is not None or self.tabs.currentIndex():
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
        floors = {cup: CupFloor.from_reading(reading, self._positions[cup], mm) for cup, reading in first.items()}
        current = self._readings[-1].cup if self._readings and self._thread is not None else None
        self._show_floors(floors, -middle * mm if summary else None, current)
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

    def _show_floors(self, floors, middle, current=None):
        if middle is None:
            depths = [floor.depth for floor in floors.values() if floor.depth is not None]
            middle = median(depths) if depths else None
        self._floors, self._middle, self._current = floors, middle, current
        self._refresh_bottom()

    def _toggle_cup(self, cup):
        self._select(cup)
        if cup in self._bottom.cups_used or cup in self._bottom.cups_excluded:
            self._toggled.symmetric_difference_update({cup})
            self._refresh_bottom()

    def _reset_bottom(self):
        self._toggled.clear()
        self._refresh_bottom()

    def _refresh_bottom(self):
        floors, middle = self._floors, self._middle
        self._bottom = bottom = tray_bottom(floors, self.sigma.value(), self._toggled)
        self._scale = (self._viewing and self._viewing.counts_per_cm) or self._counts_per_cm
        mm = 10 / self._scale
        heights = {cup: middle - floor.depth for cup, floor in floors.items()
                   if floor.depth is not None and middle is not None}
        notes = {cup: cup_note(floor, middle) for cup, floor in floors.items()}
        for cup in bottom.cups_excluded:
            notes[cup] += '\nTray bottom: excluded'
        scale = max([.2] + [abs(value) for value in heights.values()])
        current = self._selected or self._current
        self.map.show_heights(heights, notes, scale, current, bottom.cups_excluded)
        self.plot.show_heights(heights, notes, scale, current, middle, bottom, mm)
        self.reset_bottom.setEnabled(bool(self._toggled))
        old = self._config.motion.sample_bottom
        summary = f'{len(bottom.cups_used)} kept of {bottom.n_found}'
        change = f'Now {old} counts, {-old * mm:.2f} mm'
        if bottom.counts is not None:
            summary += (f' · mean {bottom.mean_counts:.1f} counts ({-bottom.mean_counts * mm:.2f} mm)'
                        f' · SD {bottom.sd_counts:.1f} counts')
            delta = (bottom.counts - old) * mm
            direction = f'{abs(delta):.2f} mm {"higher" if delta > 0 else "lower"}' if delta else 'no change'
            change += f' → {bottom.counts} counts, {direction}'
        hint = 'By hand · ' if self._toggled else ''
        if bottom.cups_excluded:
            hint += 'Excluded cups ' + format_cups(bottom.cups_excluded) + '. '
        self.bottom_summary.setText(f'{summary}\n{change}\n{hint}Click a cup to include or exclude it.')
        self._check_bottom()

    def _bottom_blocker(self):
        if self._running or self._thread is not None:
            return 'Wait for the motors to stop.'
        if (self._config.general.nocomm or not self._hardware or self._backend.simulated is True
                or (self._viewing and self._viewing.practice)):
            return "Practice surveys can't set the station's tray bottom."
        if self._problem:
            return self._problem
        if self._busy and self._busy():
            return 'Wait for the active run to finish.'
        if self._backend.is_connected():
            return 'Wait for the motors to stop and disconnect.'
        operator = str(self._config.general.operator or '').strip()
        if not operator or getattr(self._owner, '_signed_in_operator', operator) != operator:
            return 'Sign in before setting the tray bottom.'
        if self._bottom.counts is None or not (self._viewing or self._files):
            return 'Keep at least one cup with a floor reading.'
        if self._bottom.counts >= min(0, self._config.motion.sample_top):
            return 'The tray bottom must be below SampleTop.'
        return ''

    def _check_bottom(self):
        reason = self._bottom_blocker()
        self.set_bottom_button.setEnabled(not reason)
        self.set_bottom_button.setToolTip(reason)
        return not reason

    def _set_bottom(self):
        if not self._check_bottom():
            return
        folder = (self._viewing or self._files).folder
        survey = read_survey(folder)
        title = 'Set tray bottom'
        target = folder / 'tray_bottom.json'
        resolved = folder.resolve()
        if (survey.practice or 'SIMULATED' in (part.upper() for part in resolved.parts)
                or not resolved.is_relative_to(self._root.resolve()) or target.is_symlink()
                or folder not in run_folders(self._root, 'tray_survey')):
            QtWidgets.QMessageBox.warning(self, title, 'Choose a station survey in the data folder.')
            return
        bottom = self._bottom
        buttons = QtWidgets.QMessageBox.StandardButton
        if (survey.status != 'complete' or bottom.n_found < (survey.asked or 0)
                or bottom.n_found < (survey.found or 0)):
            answer = QtWidgets.QMessageBox.question(self, title,
                f'This survey is incomplete. Only {bottom.n_found} cup floors were found. Continue?',
                buttons.Yes | buttons.No, buttons.No)
            if answer != buttons.Yes:
                return
        motion = self._config.motion
        old, new = motion.sample_bottom, bottom.counts
        mm = 10 / self._scale
        answer = QtWidgets.QMessageBox.question(self, title,
            f'{old} counts ({-old * mm:.2f} mm below top) → {new} counts ({-new * mm:.2f} mm below top)\n\n'
            'Sample heights, the survey depth and pickup limits use this value.\n\nSet the tray bottom?',
            buttons.Yes | buttons.No, buttons.No)
        if answer != buttons.Yes or not self._check_bottom() or self._bottom is not bottom:
            return
        k = self.sigma.value()
        source = dict(counts=new, mm_below_top=round(-new * mm, 2),
                      method='by hand' if self._toggled else f'{k:g} sigma', k=k,
                      cups_used=list(bottom.cups_used), cups_excluded=list(bottom.cups_excluded),
                      n_found=bottom.n_found, mean_counts=round(bottom.mean_counts, 2),
                      sd_counts=round(bottom.sd_counts, 2), counts_per_cm=self._scale,
                      survey=folder.name, set_at=datetime.now(timezone.utc).isoformat(),
                      operator=self._config.general.operator.strip(), previous_counts=old)
        record = QtCore.QSaveFile(str(target))
        previous = motion.sample_bottom_source
        try:
            payload = json.dumps(source, indent=2, allow_nan=False).encode('utf-8')
            if (not record.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
                    or record.write(payload) != len(payload) or not record.flush()):
                raise OSError(record.errorString())
            motion.sample_bottom, motion.sample_bottom_source = new, source
            self._config.save()
        except (OSError, ValueError, TypeError) as exc:
            motion.sample_bottom, motion.sample_bottom_source = old, previous
            if record.isOpen():
                record.cancelWriting()
                record.commit()  # Close and discard the cancelled temporary file now.
            QtWidgets.QMessageBox.warning(self, title, f'Could not save the tray bottom. {exc}')
            return
        logger.info('Tray bottom set: %s', source)
        message = 'Saved. Restart RAPID Main so every motor routine uses the new tray bottom.'
        if not record.commit():
            logger.warning('Could not save tray_bottom.json in %s: %s', folder, record.errorString())
            message += f'\nThe survey copy could not be saved. {record.errorString()}'
        self._refresh_bottom()
        QtWidgets.QMessageBox.information(self, title, message)

    def _select(self, cup):
        self._selected = self.map.current = cup
        self.map.update()
        self.plot.select(cup)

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
        if self._survey is not None:
            self._refresh_history()
        if self._close_when_done:
            self.close()

    def _open_folder(self):
        result = self._viewing if self.tabs.currentIndex() else self._files
        if result is not None:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(result.folder)))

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
