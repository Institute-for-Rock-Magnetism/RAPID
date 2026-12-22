"""The SQUID Height Survey's graph: hover to read values, switch lines, zoom to the top."""
from __future__ import annotations

from bisect import bisect_left

from PySide6 import QtCore, QtWidgets

from rapid_main.glass_theme import TOKENS
from rapidpy_common.glass import TOKENS as GLASS, style_glass_plot
from rapidpy_common.plots import pg

COLORS = {'Total': TOKENS.ink, 'X': '#7A0219', 'Y': '#0F766E', 'Z': '#B7791F'}
FIT = '#257de0'
HINT = 'Point at the graph to read a value. Scroll to zoom, drag to move, double-click to show everything.'


class HeightPlot(QtWidgets.QWidget):
    """Heights are the chip's middle in mm above (+) or below (−) the set position."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.points, self.scale, self.peak = [], 1., None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bar = QtWidgets.QHBoxLayout()
        layout.addLayout(bar)
        self.switches = {}
        for name in (*COLORS, 'Fit'):
            box = QtWidgets.QCheckBox(name)
            box.setChecked(True)
            box.setStyleSheet(f'QCheckBox {{ color: {COLORS.get(name, FIT)}; font-weight: 600; }}')
            box.setToolTip('Show or hide the fitted line' if name == 'Fit' else f'Show or hide {name}')
            box.toggled.connect(self._draw)
            self.switches[name] = box
            bar.addWidget(box)
        bar.addStretch(1)
        self.percent = QtWidgets.QCheckBox('% of peak')
        self.percent.setToolTip('Show every line as a share of the strongest total signal')
        self.percent.toggled.connect(self._change_unit)
        bar.addWidget(self.percent)
        self.top_button = QtWidgets.QPushButton('Zoom to Top')
        self.top_button.setToolTip('Look closely at the strongest part of the total signal')
        self.top_button.clicked.connect(self.zoom_to_top)
        self.all_button = QtWidgets.QPushButton('Show All')
        self.all_button.clicked.connect(self.show_all)
        for button in (self.top_button, self.all_button):
            button.setAutoDefault(False)
            bar.addWidget(button)

        self.plot = pg.PlotWidget()
        self.plot.setMinimumHeight(340)
        self.plot.setMenuEnabled(False)
        self.plot.setAccessibleName('SQUID signal by chip height')
        style_glass_plot(self.plot)
        self.plot.setLabel('bottom', 'Chip above (+) or below (−) the set position, mm')
        self.plot.getAxis('bottom').enableAutoSIPrefix(False)
        self.plot.getAxis('left').enableAutoSIPrefix(False)
        layout.addWidget(self.plot, 1)
        self.readout = QtWidgets.QLabel(HINT)
        self.readout.setWordWrap(True)
        self.readout.setMinimumHeight(self.readout.fontMetrics().lineSpacing() * 2)
        self.readout.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.readout)

        self.zone = pg.LinearRegionItem((0, 0), movable=False, brush=pg.mkBrush(37, 125, 224, 36), pen=pg.mkPen(None))
        self.zone.setZValue(-20)
        self.set_line = pg.InfiniteLine(0, pen=pg.mkPen(TOKENS.muted, width=1.5), label='Set position',
                                        labelOpts={'color': TOKENS.ink, 'position': .06, 'fill': GLASS.plot_bg})
        self.peak_line = pg.InfiniteLine(0, pen=pg.mkPen(FIT, width=2), label='Center',
                                         labelOpts={'color': FIT, 'position': .16, 'fill': GLASS.plot_bg})
        self.cursor = pg.InfiniteLine(0, pen=pg.mkPen(TOKENS.muted, width=1, style=QtCore.Qt.PenStyle.DotLine))
        self.marks = pg.ScatterPlotItem(size=11, pen=pg.mkPen('#ffffff', width=1.5))
        self.marks.setZValue(20)
        for item in (self.zone, self.set_line, self.peak_line, self.cursor, self.marks):
            self.plot.addItem(item, ignoreBounds=True)
        for item in (self.zone, self.peak_line, self.cursor):
            item.hide()
        self.curves = {}
        for name, color in COLORS.items():
            total = name == 'Total'
            self.curves[name] = self.plot.plot(pen=pg.mkPen(color, width=2.4 if total else 1.4), symbol='o',
                                               symbolSize=6 if total else 4, symbolBrush=color, symbolPen=None)
        self.fit_curve = self.plot.plot(pen=pg.mkPen(FIT, width=3, style=QtCore.Qt.PenStyle.DashLine))
        self.fit_curve.setZValue(10)
        self.plot.scene().sigMouseMoved.connect(self._hover)
        self.plot.scene().sigMouseClicked.connect(lambda event: self.show_all() if event.double() else None)
        self._change_unit()

    def clear(self):
        self.set_data([], None)
        self.show_all()

    def set_data(self, points, peak):
        """``points`` are HeightPoints and ``peak`` is the fitted Peak, or None while the survey runs."""
        self.points = sorted(points, key=lambda point: point.offset_mm)
        self.peak = peak
        self.top_button.setEnabled(bool(self.points))
        self.zone.setVisible(peak is not None)
        self.peak_line.setVisible(peak is not None)
        if peak is not None:
            self.zone.setRegion((peak.zone_low_mm, peak.zone_high_mm))
            self.peak_line.setValue(peak.offset_mm)
        self._leave()
        self._draw()

    def _change_unit(self):
        self.plot.setLabel('left', 'Share of the strongest total signal, %' if self.percent.isChecked() else 'Moment, emu')
        self._draw()
        self.show_all()

    def _reference(self):
        return self.peak.signal_emu if self.peak else max((point.total_emu for point in self.points), default=1.) or 1.

    def _draw(self):
        self.scale = 100 / self._reference() if self.percent.isChecked() else 1.
        x = [point.offset_mm for point in self.points]
        for name, curve in self.curves.items():
            curve.setData(x, [self.value(point, name) * self.scale for point in self.points])
            curve.setVisible(self.switches[name].isChecked())
        xs, ys = [], []
        if self.peak:
            low, span = self.peak.fit_low_mm, self.peak.fit_high_mm - self.peak.fit_low_mm
            xs = [low + span * step / 160 for step in range(161)]
            ys = [self.peak.signal(value) * self.scale for value in xs]
        self.fit_curve.setData(xs, ys)
        self.fit_curve.setVisible(self.switches['Fit'].isChecked())
        self._leave()

    @staticmethod
    def value(point, name):
        return point.total_emu if name == 'Total' else point.moment_emu['XYZ'.index(name)]

    def show_all(self):
        self.plot.enableAutoRange()

    def zoom_to_top(self):
        """The top 6 % of the total signal, where the zone's edges can be told apart."""
        if not self.points:
            return
        self.switches['Total'].setChecked(True)
        strongest = self._reference()
        top = [point.offset_mm for point in self.points if point.total_emu >= .95 * strongest]
        if self.peak:
            top += [self.peak.zone_low_mm, self.peak.zone_high_mm]
        highest = max(strongest, *(point.total_emu for point in self.points)) * self.scale
        self.plot.setXRange(min(0, *top), max(0, *top), padding=.06)
        self.plot.setYRange(.94 * strongest * self.scale, highest, padding=.05)

    def _leave(self):
        self.cursor.hide()
        self.marks.setData([], [])
        self.readout.setText(HINT)

    def _hover(self, place):
        box = self.plot.getPlotItem().vb
        if not self.points or not box.sceneBoundingRect().contains(place):
            self._leave()
            return
        self.show_point(box.mapSceneToView(place).x())

    def show_point(self, offset_mm):
        """Mark the reading nearest this height and write out its values."""
        offsets = [point.offset_mm for point in self.points]
        at = bisect_left(offsets, offset_mm)
        point = min(self.points[max(0, at - 1):at + 1], key=lambda p: abs(p.offset_mm - offset_mm))
        shown = [name for name in COLORS if self.switches[name].isChecked()]
        self.cursor.setValue(point.offset_mm)
        self.cursor.show()
        self.marks.setData([point.offset_mm] * len(shown), [self.value(point, name) * self.scale for name in shown],
                           brush=[pg.mkBrush(COLORS[name]) for name in shown])
        share = 100 * point.total_emu / self._reference()
        values = '   '.join(f'{name} {self.value(point, name):.3e}' for name in COLORS)
        self.readout.setText(f'{point.offset_mm:+.1f} mm from the set position   Lift {point.position:,d} counts   '
                             f'{share:.1f} % of the peak\n{values} emu')

    def leaveEvent(self, event):
        self._leave()
        super().leaveEvent(event)
