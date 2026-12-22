"""The SQUID Height Survey's graph: hover to read values, switch lines, zoom to the top."""
from __future__ import annotations

from bisect import bisect_left
import math

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.glass_theme import TOKENS
from rapidpy_common.glass import TOKENS as GLASS, style_glass_plot
from rapidpy_common.plots import pg

COLORS = {'Total': TOKENS.ink, 'X': '#D0202E', 'Y': '#1B8A3A', 'Z': '#1F5FD0'}
FIT = '#C77700'        # amber, apart from the red, green and blue axes
TITLE = {'color': TOKENS.ink, 'font-size': '10.5pt', 'font-weight': '600'}
HINT = 'Point at the graph to read a value. Scroll to zoom, drag to move, double-click to show everything.'


TICK = 6        # px
NEAR = 16       # px from a dot that counts as pointing at it


class TickAxis(pg.AxisItem):
    """An axis with a real tick mark at every number. pyqtgraph turns its own into faint grid lines."""

    def __init__(self, orientation):
        super().__init__(orientation)
        self.setStyle(tickTextOffset=TICK + 4)

    def drawPicture(self, p, axisSpec, tickSpecs, textSpecs):
        super().drawPicture(p, axisSpec, tickSpecs, textSpecs)
        _pen, start, _end = axisSpec
        p.setPen(pg.mkPen(TOKENS.ink, width=1.2))
        for rect, _flags, _text in textSpecs:
            at = rect.center()
            if self.orientation == 'bottom':
                p.drawLine(QtCore.QPointF(at.x(), start.y()), QtCore.QPointF(at.x(), start.y() + TICK))
            else:
                p.drawLine(QtCore.QPointF(start.x() - TICK, at.y()), QtCore.QPointF(start.x(), at.y()))


PICK = '#7B2FBE'     # purple, the center the operator chooses


class HeightPlot(QtWidgets.QWidget):
    picked = QtCore.Signal(float)       # mm, while the chosen center is dragged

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

        self.plot = pg.PlotWidget(axisItems={side: TickAxis(side) for side in ('left', 'bottom')})
        self.plot.setAntialiasing(True)
        self.plot.setMinimumHeight(340)
        self.plot.setMenuEnabled(False)
        self.plot.setAccessibleName('SQUID signal by chip height')
        style_glass_plot(self.plot)
        self.plot.setLabel('bottom', 'Z distance from the set position, mm (+ above, − below)', **TITLE)
        self.plot.getAxis('bottom').enableAutoSIPrefix(False)
        self.plot.getAxis('left').enableAutoSIPrefix(False)
        layout.addWidget(self.plot, 1)
        self.readout = QtWidgets.QLabel(HINT)
        self.readout.setWordWrap(True)
        self.readout.setMinimumHeight(self.readout.fontMetrics().lineSpacing() * 2)
        self.readout.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.readout)

        self.zone = pg.LinearRegionItem((0, 0), movable=False, brush=pg.mkBrush(230, 160, 40, 40), pen=pg.mkPen(None))
        self.zone.setZValue(-20)
        self.set_line = pg.InfiniteLine(0, pen=pg.mkPen(TOKENS.muted, width=1.5), label='Set position',
                                        labelOpts={'color': TOKENS.ink, 'position': .06, 'fill': GLASS.plot_bg})
        self.peak_line = pg.InfiniteLine(0, pen=pg.mkPen(FIT, width=2), label='Fit center',
                                         labelOpts={'color': FIT, 'position': .16, 'fill': GLASS.plot_bg})
        self.zone_text = pg.TextItem(color=FIT, anchor=(.5, 0), fill=GLASS.plot_bg)
        self.zone_text.setZValue(12)
        self.pick_line = pg.InfiniteLine(0, movable=True, pen=pg.mkPen(PICK, width=2.5), hoverPen=pg.mkPen(PICK, width=5),
                                         label='Chosen center', labelOpts={'color': PICK, 'position': .26,
                                                                           'fill': GLASS.plot_bg})
        self.pick_line.setZValue(15)
        self.pick_line.sigDragged.connect(lambda line: self.picked.emit(float(line.value())))
        self.cursor = pg.InfiniteLine(0, pen=pg.mkPen(TOKENS.muted, width=1, style=QtCore.Qt.PenStyle.DotLine))
        self.marks = pg.ScatterPlotItem(size=11, antialias=True, pen=pg.mkPen('#ffffff', width=1.5))
        self.marks.setZValue(20)
        for item in (self.zone, self.zone_text, self.set_line, self.peak_line, self.pick_line, self.cursor, self.marks):
            self.plot.addItem(item, ignoreBounds=True)
        for item in (self.zone, self.zone_text, self.peak_line, self.pick_line, self.cursor):
            item.hide()
        self.curves = {}
        for name, color in COLORS.items():
            total = name == 'Total'
            self.curves[name] = self.plot.plot(pen=pg.mkPen(color, width=2.4 if total else 1.4), symbol='o',
                                               symbolSize=6 if total else 4, symbolBrush=color, symbolPen=None,
                                               antialias=True)
        self.fit_curve = self.plot.plot(pen=pg.mkPen(FIT, width=3, style=QtCore.Qt.PenStyle.DashLine), antialias=True)
        self.fit_curve.setZValue(10)
        self.tip = QtWidgets.QLabel(self.plot)
        self.tip.setObjectName('heightTip')
        self.tip.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.tip.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.tip.setStyleSheet(f'#heightTip {{ background: #ffffff; color: {TOKENS.ink}; border: 1px solid '
                               f'{TOKENS.muted}; border-radius: 6px; padding: 6px 8px; }}')
        self.tip.hide()
        self.plot.getPlotItem().vb.sigRangeChanged.connect(self._place_zone_text)
        self.plot.scene().sigMouseMoved.connect(self._hover)
        self.plot.scene().sigMouseClicked.connect(lambda event: self.show_all() if event.double() else None)
        self._change_unit()

    def _place_zone_text(self, *_args):
        """Keep the zone's length readable, under the total signal."""
        if self.peak is not None:
            low, high = self.plot.viewRange()[1]
            self.zone_text.setPos((self.peak.zone_low_mm + self.peak.zone_high_mm) / 2, low + .88 * (high - low))

    def set_pick(self, offset_mm, low=None, high=None):
        """Show the chosen center, kept between the measured heights. None hides it."""
        self.pick_line.setVisible(offset_mm is not None)
        if offset_mm is not None:
            if low is not None:
                self.pick_line.setBounds((low, high))
            self.pick_line.setValue(offset_mm)

    def clear(self):
        self.set_data([], None)
        self.show_all()

    def set_data(self, points, peak):
        """``points`` are HeightPoints and ``peak`` is the fitted Peak, or None while the survey runs."""
        self.points = sorted(points, key=lambda point: point.offset_mm)
        self.peak = peak
        self.top_button.setEnabled(bool(self.points))
        self.zone.setVisible(peak is not None)
        self.zone_text.setVisible(peak is not None)
        self.peak_line.setVisible(peak is not None and peak.center_known)
        if peak is not None:
            self.zone.setRegion((peak.zone_low_mm, peak.zone_high_mm))
            self.zone_text.setText(f'Flat peak {peak.zone_high_mm - peak.zone_low_mm:.1f} mm'
                                   + (' or more' if peak.zone_cut else ''))
            self._place_zone_text()
            self.peak_line.setValue(peak.offset_mm)
        self._leave()
        self._draw()

    def _change_unit(self):
        self.plot.setLabel('left', 'Share of the strongest total signal, %' if self.percent.isChecked()
                           else 'Moment minus baseline, emu', **TITLE)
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
        self.tip.hide()
        self.readout.setText(HINT)

    def _hover(self, place):
        box = self.plot.getPlotItem().vb
        if not self.points or not box.sceneBoundingRect().contains(place):
            self._leave()
            return
        point = self.show_point(box.mapSceneToView(place).x())
        dots = {name: self._dot(point, name) for name in COLORS if self.switches[name].isChecked()}
        far = {name: math.hypot(dot.x() - place.x(), dot.y() - place.y()) for name, dot in dots.items()}
        nearest = min(far, key=far.get, default=None)
        if nearest is None or far[nearest] > NEAR:
            self.tip.hide()
        else:
            self.show_tip(point, nearest)

    def _dot(self, point, name):
        """Where this reading's dot is, in the graph's pixels."""
        return self.plot.getPlotItem().vb.mapViewToScene(
            QtCore.QPointF(point.offset_mm, self.value(point, name) * self.scale))

    def show_tip(self, point, name):
        """A box beside one dot with its values. The line pointed at is bold."""
        rows = ''.join(
            f'<tr><td style="color:{COLORS[line]}">{"<b>" if line == name else ""}{line}{"</b>" if line == name else ""}'
            f'&nbsp;&nbsp;</td><td align="right">{"<b>" if line == name else ""}{self.value(point, line):.4e} emu'
            f'{"</b>" if line == name else ""}</td></tr>' for line in COLORS)
        self.tip.setText(f'<b>Z {point.offset_mm:+.2f} mm</b><br>Lift {point.position:,d} counts<br>'
                         f'{100 * point.total_emu / self._reference():.1f} % of the peak<table>{rows}</table>')
        self.tip.adjustSize()
        dot = self.plot.mapFromScene(self._dot(point, name))
        x = dot.x() + 14 if dot.x() + 14 + self.tip.width() < self.plot.width() else dot.x() - 14 - self.tip.width()
        y = max(4, min(self.plot.height() - self.tip.height() - 4, dot.y() - self.tip.height() // 2))
        self.tip.move(round(x), round(y))
        self.tip.show()
        self.tip.raise_()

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
        self.readout.setText(f'Z {point.offset_mm:+.1f} mm from the set position   Lift {point.position:,d} counts   '
                             f'{share:.1f} % of the peak\n{values} emu')
        return point

    def leaveEvent(self, event):
        self._leave()
        super().leaveEvent(event)
