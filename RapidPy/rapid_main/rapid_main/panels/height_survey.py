"""The SQUID Height Survey's form, live plot and result in Calibration Center."""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from rapid_main.glass_theme import TOKENS
from rapid_main.squid_height_survey import (
    MAX_PAST_MM, HeightSurveyRequest, describe, height_points,
)
from rapidpy_common.glass import style_glass_plot
from rapidpy_common.plots import pg

COLORS = {'Total': None, 'X': '#7A0219', 'Y': '#0F766E', 'Z': '#B7791F'}


class HeightSurveyPanel(QtWidgets.QWidget):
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
        self.plot = pg.PlotWidget()
        self.plot.setMinimumHeight(260)
        self.plot.setMenuEnabled(False)
        self.plot.setAccessibleName('SQUID signal by chip height')
        self.plot.setLabel('bottom', 'Chip above (+) or below (−) the set position', units=None)
        self.plot.setLabel('left', 'Moment, emu')
        style_glass_plot(self.plot)
        self.plot.addLegend(offset=(-10, 10))
        self.plot.addItem(pg.InfiniteLine(0, pen=pg.mkPen(TOKENS.muted, width=1), label='Set position (0 mm)',
                                          labelOpts={'color': TOKENS.ink, 'position': .08}))
        self.peak_line = pg.InfiniteLine(0, pen=pg.mkPen('#257de0', width=2), label='Peak',
                                         labelOpts={'color': '#257de0', 'position': .2})
        self.peak_line.hide()
        self.plot.addItem(self.peak_line)
        self.zone = pg.LinearRegionItem((0, 0), movable=False, brush=pg.mkBrush(37, 125, 224, 40), pen=pg.mkPen(None))
        self.zone.setZValue(-20)
        self.zone.hide()
        self.plot.addItem(self.zone)
        self.curves = {}
        for name, color in COLORS.items():
            color, width = color or TOKENS.ink, 2.5 if name == 'Total' else 1.4
            self.curves[name] = self.plot.plot(pen=pg.mkPen(color, width=width), name=name, symbol='o',
                                               symbolSize=6 if name == 'Total' else 4, symbolBrush=color, symbolPen=None)
        self.fit_curve = self.plot.plot(pen=pg.mkPen('#257de0', width=3, style=QtCore.Qt.PenStyle.DashLine),
                                        name='Fit and optimal zone')
        self.fit_curve.setZValue(10)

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

    def clear(self):
        self.peak_line.hide()
        self.zone.hide()
        self.fit_curve.setData([], [])
        for curve in self.curves.values():
            curve.setData([], [])

    def show_readings(self, plan, readings, thickness_counts=None):
        thickness = plan.request.thickness_mm * plan.counts_per_mm if thickness_counts is None else thickness_counts
        points = height_points(plan, list(readings), thickness)
        x = [point.offset_mm for point in points]
        self.curves['Total'].setData(x, [point.total_emu for point in points])
        for index, name in enumerate('XYZ'):
            self.curves[name].setData(x, [point.moment_emu[index] for point in points])

    def show_fit(self, plan, readings, fit):
        self.show_readings(plan, readings, fit.thickness_mm * plan.counts_per_mm)
        if fit.peak:
            self.peak_line.setValue(fit.peak.offset_mm)
            self.peak_line.show()
            self.zone.setRegion((fit.peak.zone_low_mm, fit.peak.zone_high_mm))
            self.zone.show()
            span = fit.peak.fit_high_mm - fit.peak.fit_low_mm
            x = [fit.peak.fit_low_mm + span * step / 80 for step in range(81)]
            self.fit_curve.setData(x, [fit.peak.signal(value) for value in x])
        return describe(fit, plan)
