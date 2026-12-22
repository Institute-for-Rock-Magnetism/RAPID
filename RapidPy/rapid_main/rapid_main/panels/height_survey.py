"""The SQUID Height Survey's form, live plot and result in Calibration Center."""
from __future__ import annotations

from datetime import datetime
import math
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from rapid_main.calibration_archive import run_folders
from rapid_main.panels.height_plot import COLORS, HeightPlot
from rapid_main.squid_height_survey import (
    MAX_ABOVE_MM, MAX_PAST_MM, MAX_THICK_MM, HeightSurveyRequest, baseline_axes, baseline_lines, describe, height_points, open_survey,
)

HISTORY_LIMIT = 50
RESULTS = {'good': 'Inside the zone', 'move': 'Outside the zone', 'deeper': 'Not reached (go deeper)',
           'higher': 'Not reached (start higher)', 'weak': 'Signal too weak', 'incomplete': 'Stopped early'}


class CenterChoice(QtWidgets.QGroupBox):
    """The measurement center: starts at the fit, can be edited, and is applied to Settings."""

    def __init__(self, plot, parent=None):
        super().__init__('Measurement center', parent)
        self.plot, self.plan, self.peak, self.folder = plot, None, None, None
        self.current = lambda: None         # MeasPos in Settings now
        self.apply = None                   # apply(source) saves it, and returns whether it did
        layout = QtWidgets.QVBoxLayout(self)
        self.hint = QtWidgets.QLabel()
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        row = QtWidgets.QHBoxLayout()
        layout.addLayout(row)
        self.mm = QtWidgets.QDoubleSpinBox()
        self.mm.setDecimals(2)
        self.mm.setSingleStep(.5)
        self.mm.setSuffix(' mm')
        self.mm.setAccessibleName('Center from the set position')
        self.counts = QtWidgets.QSpinBox()
        self.counts.setGroupSeparatorShown(True)
        self.counts.setSingleStep(10)
        self.counts.setSuffix(' counts')
        self.counts.setAccessibleName('Center as MeasPos')
        for spin in (self.mm, self.counts):
            spin.setKeyboardTracking(False)
            spin.setMinimumWidth(150)
        self.fit_button = QtWidgets.QPushButton('Use Fit')
        self.fit_button.setToolTip('Go back to the center RAPID fitted')
        self.apply_button = QtWidgets.QPushButton('Apply to Settings…')
        for label, widget in (('From set position:', self.mm), ('MeasPos:', self.counts)):
            row.addWidget(QtWidgets.QLabel(label))
            row.addWidget(widget)
        for button in (self.fit_button, self.apply_button):
            button.setAutoDefault(False)
            row.addWidget(button)
        row.addStretch(1)
        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(self.note.fontMetrics().lineSpacing() * 4)
        self.note.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        layout.addWidget(self.note)
        self.mm.valueChanged.connect(lambda mm: self.choose(self._counts(mm)))
        self.counts.valueChanged.connect(self.choose)
        self.plot.picked.connect(lambda mm: self.choose(self._counts(mm)))
        self.fit_button.clicked.connect(self.use_fit)
        self.apply_button.clicked.connect(self._apply)
        self.offer(None, None, None)

    def _counts(self, mm):
        return round(self.plan.meas_pos + mm * self.plan.counts_per_mm)

    def offer(self, plan, fit, folder):
        """Ready to choose from a finished survey, or empty for None."""
        self.plan, self.folder = plan, Path(folder) if folder else None
        self.peak = fit.peak if fit is not None else None
        self.fitted = self.peak is not None and self.peak.center_known
        points = self.plot.points
        ready = plan is not None and len(points) > 1
        for widget in (self.mm, self.counts, self.apply_button):
            widget.setEnabled(ready)
        self.fit_button.setEnabled(ready and self.fitted)
        if not ready:
            self.plan = None
            self.plot.set_pick(None)
            self.hint.setText('Finish a survey, or pick one from the history, to choose the center.')
            self.note.clear()
            return
        self.hint.setText('Starts at the fit. Type a value or drag the purple line, then apply it.' if self.fitted else
                          'This survey did not find the center, so this starts at the set position. '
                          'Survey further past it before you change the setting.')
        low, high = points[0].offset_mm, points[-1].offset_mm
        ends = math.ceil(plan.meas_pos + low * plan.counts_per_mm), math.floor(plan.meas_pos + high * plan.counts_per_mm)
        for spin, limits in ((self.mm, (low, high)), (self.counts, ends)):
            with QtCore.QSignalBlocker(spin):
                spin.setRange(*limits)
        self.plot.set_pick(self.peak.offset_mm if self.fitted else 0., low, high)
        self.use_fit()

    def use_fit(self):
        self.choose(self._counts(self.peak.offset_mm if self.fitted else 0.))

    def choose(self, counts):
        if self.plan is None:
            return
        counts = max(self.counts.minimum(), min(self.counts.maximum(), int(counts)))
        for spin, value in ((self.counts, counts), (self.mm, self.offset(counts))):
            with QtCore.QSignalBlocker(spin):
                spin.setValue(value)
        self.plot.set_pick(self.offset(counts))
        self.refresh()

    def offset(self, counts):
        return (counts - self.plan.meas_pos) / self.plan.counts_per_mm

    def share(self, name, counts):
        """Signal at this height as a share of that line's strongest reading, %."""
        points = self.plot.points
        values = [abs(self.plot.value(point, name)) for point in points]
        at = self.offset(counts)
        after = next((i for i, point in enumerate(points) if point.offset_mm >= at), len(points) - 1)
        before = max(0, after - 1)
        a, b = points[before].offset_mm, points[after].offset_mm
        part = 0. if b == a else max(0., min(1., (at - a) / (b - a)))
        return 100 * (values[before] + part * (values[after] - values[before])) / (max(values) or 1.)

    def refresh(self):
        if self.plan is None:
            return
        counts, now = self.counts.value(), self.current()
        lines = ['Signal here: ' + ', '.join(f'{name} {self.share(name, counts):.1f} %' for name in COLORS)
                 + ' of each line\'s strongest reading.']
        if self.peak:
            at, low, high = self.offset(counts), self.peak.zone_low_mm, self.peak.zone_high_mm
            lines.append(f'Inside the optimal zone, {min(at - low, high - at):.1f} mm from its nearest edge.'
                         if low <= at <= high else 'Outside the optimal zone.')
        if now is not None:
            lines.append(f'Settings now: MeasPos {now:,d} counts' + (' (the same).' if now == counts else '.'))
        self.note.setText('\n'.join(lines))
        self.apply_button.setEnabled(self.apply is not None and now != counts)

    def source(self):
        counts = self.counts.value()
        fitted = self._counts(self.peak.offset_mm) if self.fitted else None
        return dict(counts=counts, survey=self.folder.name if self.folder else '', survey_meas_pos=self.plan.meas_pos,
                    fit_counts=fitted, method='fit' if counts == fitted else 'chosen by hand',
                    counts_per_cm=self.plan.counts_per_cm)

    def _apply(self):
        self.counts.interpretText()
        self.mm.interpretText()
        if self.apply is not None and self.plan is not None and self.apply(self.source(), self.folder):
            self.refresh()


class HeightSurveyPanel(QtWidgets.QWidget):
    opened = QtCore.Signal(str)      # the result text of a saved survey

    def __init__(self, parent=None):
        super().__init__(parent)
        # Calibration Center places ``finish_button`` beside Start and Stop, and ``plot`` below them.
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        intro = QtWidgets.QLabel(
            'Checks the SQUID measurement position with a thin rock chip, or a core up to '
            f'{MAX_THICK_MM:g} mm high. RAPID picks it up, lowers it through '
            'the measurement zone and slightly past it, then puts it back. The lift stops at the first resistance.')
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QtWidgets.QFormLayout()
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)
        self.name = QtWidgets.QLineEdit('Rock chip')
        self.cup = QtWidgets.QSpinBox()
        self.cup.setRange(1, 100)
        self.cup.setValue(45)
        self.thickness = self._mm(1.2, MAX_THICK_MM, 2, .1)
        self.above = self._mm(30, MAX_ABOVE_MM, 60, 5)
        self.past = self._mm(0, MAX_PAST_MM, 10, 1)
        self.past.setToolTip(f'RAPID never goes more than {MAX_PAST_MM:g} mm past the set position. '
                             'Start small if you are not sure how far the lift can go.')
        self.step = self._mm(1, 10, 2, .5)
        for label, widget in (('Chip or core name:', self.name), ('It is in cup:', self.cup),
                              ('Its height:', self.thickness), ('Start above set position:', self.above),
                              ('Go past set position by:', self.past), ('Step:', self.step)):
            form.addRow(label, widget)
            widget.setAccessibleName(label.rstrip(':'))
        self.finish_button = QtWidgets.QPushButton('Finish and Return Chip')
        self.finish_button.setToolTip('Ends the scan after this reading, raises the lift and puts the chip back.')
        self.finish_button.setAutoDefault(False)
        self.finish_button.setEnabled(False)
        self.history_button = QtWidgets.QPushButton('Survey History')
        self.history_button.setToolTip('Go to the list of earlier surveys')
        self.history_button.setAutoDefault(False)
        self.data_root = lambda: Path.home() / 'RAPID_data'
        self.plot = HeightPlot()
        self.center = CenterChoice(self.plot)
        self._rows, self._before = {}, None
        self.baseline_box = QtWidgets.QGroupBox('SQUID baseline')
        zero = QtWidgets.QVBoxLayout(self.baseline_box)
        self.baseline = QtWidgets.QLabel()
        self.baseline.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.baseline.setWordWrap(True)
        self.baseline.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        zero.addWidget(self.baseline)
        self._show_baseline(None, ())
        self.history_box = QtWidgets.QGroupBox('Survey history')
        box = QtWidgets.QVBoxLayout(self.history_box)
        self.history_note = QtWidgets.QLabel()
        box.addWidget(self.history_note)
        self.history = QtWidgets.QTreeWidget()
        self.history.setHeaderLabels(['Date', 'Sample', 'Cup', 'Center', 'Optimal zone', 'Set position', 'Readings'])
        self.history.setRootIsDecorated(False)
        self.history.setAlternatingRowColors(True)
        self.history.setMinimumHeight(150)
        self.history.setAccessibleName('Survey history')
        self.history.itemSelectionChanged.connect(self._open_row)
        box.addWidget(self.history)

    @staticmethod
    def _mm(low, high, value, step):
        spin = QtWidgets.QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setDecimals(1)
        spin.setSingleStep(step)
        spin.setValue(value)
        spin.setSuffix(' mm')
        return spin

    def request(self):
        return HeightSurveyRequest(self.name.text().strip(), self.cup.value(), self.thickness.value(),
                                   self.above.value(), self.past.value(), self.step.value())

    def set_running(self, running):
        for widget in (self.name, self.cup, self.thickness, self.above, self.past, self.step):
            widget.setEnabled(not running)
        self.finish_button.setEnabled(running)
        self.history.setEnabled(not running)

    def clear(self):
        """Ready for a new survey, to be compared with the newest one saved so far."""
        self.plot.clear()
        self.center.offer(None, None, None)
        self._before = self._baseline_before(None)
        self._show_baseline(None, ())

    def _baseline_before(self, name):
        """(date, axes) of the newest survey with a baseline, older than the folder ``name`` if given."""
        for folder in run_folders(self.data_root(), 'squid_height')[:HISTORY_LIMIT]:
            if name is not None and folder.name >= name:
                continue
            try:
                plan, readings, _fit = open_survey(folder)
                axes = baseline_axes(plan, readings)
                if axes:
                    return self._started(folder), axes
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None

    @staticmethod
    def _started(folder):
        started = datetime.strptime(folder.name.removeprefix('squid-height-')[:15], '%Y%m%d-%H%M%S')
        return f'{started:%Y-%m-%d %H:%M}'

    def _show_baseline(self, plan, readings):
        axes = baseline_axes(plan, readings) if plan is not None else {}
        if not axes:
            self.baseline.setText('The zero readings appear here once the survey has taken them.')
            return
        def raw(value, sign=''):
            return '—' if value is None else f'{value:{sign}.5f}'
        head = ['', 'Start (raw)', 'Scatter', 'End (raw)', 'Change', 'Change, emu']
        if self._before:
            head.append(f'Since {self._before[0]}')
        rows = []
        for name, axis in axes.items():
            row = [f'<b><span style="color:{COLORS[name]}">{name}</span></b>', raw(axis.start), raw(axis.scatter),
                   raw(axis.end), raw(axis.change, '+'),
                   '—' if axis.change is None else f'{axis.change * axis.factor_emu:+.1e}']
            if self._before:
                row.append(raw(axis.start - self._before[1][name].start, '+'))
            rows.append(row)
        cells = lambda row, tag: '<tr>' + ''.join(f'<{tag} align="right" style="padding: 2px 14px 2px 0">{cell}</{tag}>'
                                                  for cell in row) + '</tr>'
        self.baseline.setText(
            f'<table>{cells(head, "th")}{"".join(cells(row, "td") for row in rows)}</table>'
            f'Read with the chip far above the sensors, at {plan.baseline_position:,d} counts, and already '
            'subtracted in the graph. On a steady SQUID the scatter and the changes stay small. '
            'A sudden large change can mean it lost count.')

    def show_readings(self, plan, readings, thickness_counts=None, peak=None):
        thickness = plan.request.thickness_mm * plan.counts_per_mm if thickness_counts is None else thickness_counts
        self.plot.set_data(height_points(plan, list(readings), thickness), peak)
        self._show_baseline(plan, readings)

    def show_fit(self, plan, readings, fit):
        self.show_readings(plan, readings, fit.thickness_mm * plan.counts_per_mm, fit.peak)
        return [*describe(fit, plan), *baseline_lines(plan, readings)]

    def open_saved(self, folder):
        plan, readings, fit = open_survey(folder)
        self._before = self._baseline_before(Path(folder).name)
        lines = self.show_fit(plan, readings, fit)
        self.center.offer(plan, fit, folder)
        self.plot.show_all()
        self.opened.emit('\n'.join([f'Saved survey {Path(folder).name}', *lines]))

    def refresh_history(self):
        """List the saved surveys, newest first."""
        folders = run_folders(self.data_root(), 'squid_height')[:HISTORY_LIMIT]
        self.history.blockSignals(True)
        self.history.clear()
        for folder in folders:
            cells = self._history_row(folder)
            if cells is not None:
                item = QtWidgets.QTreeWidgetItem(cells)
                item.setData(0, QtCore.Qt.ItemDataRole.UserRole, str(folder))
                self.history.addTopLevelItem(item)
        for column in range(self.history.columnCount()):
            self.history.resizeColumnToContents(column)
        self.history.blockSignals(False)
        self.history_note.setText('Click a survey to see its graph and result.' if self.history.topLevelItemCount()
                                  else 'Finished surveys appear here.')

    def _history_row(self, folder):
        try:
            key = str(folder), (folder / 'survey.json').stat().st_mtime_ns
            if key not in self._rows:
                plan, readings, fit = open_survey(folder)
                request, peak = plan.request, fit.peak
                self._rows[key] = [
                    self._started(folder), request.standard, str(request.tray_slot),
                    '—' if not peak else f'{peak.offset_mm:+.1f} mm' if peak.center_known else 'Not reached',
                    f'{peak.zone_low_mm:+.1f} to {peak.zone_high_mm:+.1f} mm' if peak else '—',
                    RESULTS.get(fit.verdict, fit.verdict),
                    str(sum(reading.phase == 'scan' for reading in readings))]
            return self._rows[key]
        except (OSError, ValueError, KeyError, TypeError):
            return None         # a survey still being written, or an unreadable one

    def _open_row(self):
        items = self.history.selectedItems()
        if not items:
            return
        try:
            self.open_saved(items[0].data(0, QtCore.Qt.ItemDataRole.UserRole))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QtWidgets.QMessageBox.warning(self, 'Could not open the survey',
                                          f'This survey could not be read. Choose another one.\n\n{exc}')
