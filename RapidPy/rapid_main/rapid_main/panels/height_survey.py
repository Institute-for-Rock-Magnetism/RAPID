"""The SQUID Height Survey's form, live plot and result in Calibration Center."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from rapid_main.calibration_archive import run_folders
from rapid_main.panels.height_plot import HeightPlot
from rapid_main.squid_height_survey import (
    MAX_PAST_MM, HeightSurveyRequest, describe, height_points, open_survey,
)

HISTORY_LIMIT = 50
RESULTS = {'good': 'Inside the zone', 'move': 'Outside the zone', 'deeper': 'Not reached (go deeper)',
           'higher': 'Not reached (start higher)', 'weak': 'Signal too weak', 'incomplete': 'Stopped early'}


class HeightSurveyPanel(QtWidgets.QWidget):
    opened = QtCore.Signal(str)      # the result text of a saved survey

    def __init__(self, parent=None):
        super().__init__(parent)
        # Calibration Center places ``finish_button`` beside Start and Stop, and ``plot`` below them.
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        intro = QtWidgets.QLabel(
            'Checks the SQUID measurement position with a thin rock chip. RAPID picks the chip up, lowers it through '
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
        self.thickness = self._mm(1.2, 25, 2, .1)
        self.above = self._mm(30, 150, 60, 5)
        self.past = self._mm(0, MAX_PAST_MM, 10, 1)
        self.past.setToolTip(f'RAPID never goes more than {MAX_PAST_MM:g} mm past the set position. '
                             'Start small if you are not sure how far the lift can go.')
        self.step = self._mm(1, 10, 2, .5)
        for label, widget in (('Chip name:', self.name), ('Chip is in cup:', self.cup),
                              ('Chip thickness:', self.thickness), ('Start above set position:', self.above),
                              ('Go past set position by:', self.past), ('Step:', self.step)):
            form.addRow(label, widget)
            widget.setAccessibleName(label.rstrip(':'))
        self.finish_button = QtWidgets.QPushButton('Finish and Return Chip')
        self.finish_button.setToolTip('Ends the scan after this reading, raises the lift and puts the chip back.')
        self.finish_button.setAutoDefault(False)
        self.finish_button.setEnabled(False)
        self.data_root = lambda: Path.home() / 'RAPID_data'
        self.plot = HeightPlot()
        self._rows = {}
        self.history_box = QtWidgets.QGroupBox('Survey history')
        box = QtWidgets.QVBoxLayout(self.history_box)
        self.history_note = QtWidgets.QLabel()
        box.addWidget(self.history_note)
        self.history = QtWidgets.QTreeWidget()
        self.history.setHeaderLabels(['Date', 'Chip', 'Cup', 'Center', 'Optimal zone', 'Set position', 'Readings'])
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
        self.plot.clear()

    def show_readings(self, plan, readings, thickness_counts=None, peak=None):
        thickness = plan.request.thickness_mm * plan.counts_per_mm if thickness_counts is None else thickness_counts
        self.plot.set_data(height_points(plan, list(readings), thickness), peak)

    def show_fit(self, plan, readings, fit):
        self.show_readings(plan, readings, fit.thickness_mm * plan.counts_per_mm, fit.peak)
        return describe(fit, plan)

    def open_saved(self, folder):
        plan, readings, fit = open_survey(folder)
        lines = self.show_fit(plan, readings, fit)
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
                started = datetime.strptime(folder.name.removeprefix('squid-height-')[:15], '%Y%m%d-%H%M%S')
                request, peak = plan.request, fit.peak
                self._rows[key] = [
                    f'{started:%Y-%m-%d %H:%M}', request.standard, str(request.tray_slot),
                    f'{peak.offset_mm:+.1f} mm' if peak else '—',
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
