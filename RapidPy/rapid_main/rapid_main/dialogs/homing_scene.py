"""A small live picture of the lift and the XY tray while the motors home.

It only draws motor readings it is given, eased between two readings. Counts from before homing
are approximate, so the tray is drawn dashed until its switches are found.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import sys

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from rapidpy_common.sample_tray import TRAY_CENTER_DROP_HOLE, tray_logical_position
from rapidpy_common.twin_cutaway import resolve_twin_palette

TURNED = 200    # counts back from the lowest reading that show an axis has left its corner switch
EASE_S = .12    # how fast the picture catches up with a new reading


@dataclass(frozen=True)
class HomingLayout:
    """What the picture needs from the station settings."""
    counts_per_cm: float = 961.
    tray_bottom: float = -5000.
    deepest: float = -120000.
    tray: tuple | None = None               # ((a, b, c), (d, e, f)): X, Y counts to tray column, row
    home: tuple[float, float] = (0., 0.)

    @classmethod
    def from_station(cls, geometry, controller, counts_per_cm):
        tray = None
        if geometry is not None and geometry.use_xy_table and len(geometry.xy_positions) >= 3:
            counts = np.array([(x, y, 1.) for _slot, x, y in geometry.xy_positions])
            cups = np.array([tray_logical_position(slot) for slot, _x, _y in geometry.xy_positions])
            fit, _rest, rank, _s = np.linalg.lstsq(counts, cups, rcond=None)
            if rank == 3:
                tray = tuple(map(tuple, fit.T.tolist()))
        return cls(abs(counts_per_cm or 961.), min(-1., controller.sample_bottom),
                   min(-2., controller.meas_pos, controller.sample_bottom * 2), tray,
                   tuple(geometry.xy_home) if tray else (0., 0.))

    def under_tube(self, x, y):
        """The tray column and row below the tube, kept near the tray."""
        column, row = (a * x + b * y + c for a, b, c in self.tray)
        return max(-1., min(11.5, column)), max(-1., min(9.9, row))


class HomingState:
    """Follows homing: 'opening', 'lift', 'corner', 'center', then 'done'. Never predicts a position."""
    ORDER = ('opening', 'lift', 'corner', 'center', 'done')

    def __init__(self, layout):
        self.layout, self.stage, self.ended = layout, 'opening', ''
        self.values, self._lowest = {}, {}

    def track(self, what, value):
        if self.ended or self.stage == 'done':
            return
        if what == 'stage':
            self.stage = {'lift': 'lift', 'xy': 'corner'}[value]
            if value == 'xy':
                self.values['lift'] = 0
            return
        self.values[what] = value
        if what != 'lift' and self.stage == 'corner':
            low = self._lowest[what] = min(value, self._lowest.get(what, value))
            if value > low + TURNED:
                self.stage = 'center'

    def finish(self):
        self.stage = 'done'
        self.values['lift'] = 0
        if self.layout.tray:
            self.values['x'], self.values['y'] = self.layout.home

    def end(self, how):
        """'stopped' or 'failed': the picture stays where the last reading was."""
        self.ended = how

    def progress(self, step):
        """'waiting', 'active', 'done', or how homing ended during this step."""
        now, step = self.ORDER.index(self.stage), self.ORDER.index(step)
        if now != step:
            return 'done' if now > step else 'waiting'
        return self.ended or 'active'

    def detail(self, step):
        if self.progress(step) == 'waiting':
            return ''
        if step == 'lift':
            if self.progress(step) == 'done':
                return 'At the top switch'
            if 'lift' not in self.values:
                return ''
            return f"{max(0., -self.values['lift'] / self.layout.counts_per_cm):.1f} cm below the top"
        if self.progress(step) == 'done':
            return 'Both switches found' if step == 'corner' else 'Center hole under the tube'
        return ' · '.join(f"{name.upper()} {self.values[name]:,}" for name in 'xy' if name in self.values)


def _round_pen(color, width):
    return QtGui.QPen(color, width, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap)


class HomingScene(QtWidgets.QWidget):
    """The fixed glass tube, the tray that moves under it, and the magnetometer below."""
    TRAY_PX, SLANT, ROW_PX = 13., 5.5, 7.5     # one cup sideways, one row back
    TOP_GAP = 46.                              # tube tip to tray with the lift at its top switch

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state, self._shown, self._beat, self.fault = state, {}, 0., ''
        self.setFixedSize(430, 330)
        self.setAccessibleName('Live picture of the glass tube and the sample tray')
        self.still = self.style().styleHint(QtWidgets.QStyle.StyleHint.SH_Widget_Animation_Duration) == 0
        self._clock = QtCore.QElapsedTimer()
        self._clock.start()
        self._timer = QtCore.QTimer(self, interval=33)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, event):
        super().showEvent(event)
        self._clock.restart()
        self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        super().hideEvent(event)

    def _tick(self):
        self.advance(self._clock.restart() / 1000)

    def advance(self, seconds):
        share = 1. if self.still else 1 - math.exp(-seconds / EASE_S)
        for name, value in self.state.values.items():
            shown = self._shown.get(name, value)
            self._shown[name] = shown + (value - shown) * share
        self._beat = 0. if self.still else (self._beat + seconds) % 1.2
        self.update()

    def drop(self, counts):
        """Pixels the tube has come down. Travel below the tray is drawn shorter than it is."""
        layout = self.state.layout
        depth, bottom, deepest = max(0., -counts), -layout.tray_bottom, -layout.deepest
        if depth <= bottom:
            return self.TOP_GAP * depth / bottom
        return self.TOP_GAP + 66 * min(1., (depth - bottom) / max(1., deepest - bottom))

    def tray_point(self, column, row, under):
        """A place on the tray, with ``under`` directly below the tube."""
        u, v = column - under[0], row - under[1]
        return QtCore.QPointF(self.width() / 2 + u * self.TRAY_PX + v * self.SLANT, 212 - v * self.ROW_PX)

    def paintEvent(self, _event):
        with QtGui.QPainter(self) as painter:
            try:
                self._paint(painter)
            except Exception as exc:   # a drawing fault must not end the app while motors move
                self._timer.stop()
                if not self.fault:
                    print(f'Homing picture stopped: {exc!r}', file=sys.stderr)
                self.fault = repr(exc)

    def _paint(self, painter):
        state, layout, colors = self.state, self.state.layout, resolve_twin_palette(self.palette())
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        area, middle, deck = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1), self.width() / 2, 212.
        back = QtGui.QLinearGradient(area.topLeft(), area.bottomLeft())
        back.setColorAt(0, colors.canvas_top)
        back.setColorAt(1, colors.canvas_bottom)
        painter.setPen(QtGui.QPen(colors.border, 1))
        painter.setBrush(back)
        painter.drawRoundedRect(area, 10, 10)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(area.adjusted(1, 1, -1, -1), 9, 9)
        painter.setClipPath(clip)

        homed_xy = state.stage == 'done'
        drop = self.drop(self._shown.get('lift', 0))
        carriage, tip = 40 + drop, deck - self.TOP_GAP + drop
        self._magnetometer(painter, colors, middle)
        if tip > deck:
            self._tube(painter, colors, middle, deck, tip)
        if layout.tray:
            under = layout.under_tube(self._shown.get('x', layout.home[0]), self._shown.get('y', layout.home[1]))
            self._tray(painter, colors, under, homed_xy, 'x' in state.values)
        self._rail(painter, colors, middle, carriage, state.progress('lift') == 'done')
        self._tube(painter, colors, middle, carriage, min(tip, deck))
        if state.progress('lift') == 'active' and not state.ended:
            self._chevrons(painter, colors, QtCore.QPointF(middle + 26, 150), QtCore.QPointF(0, -1))
        self._captions(painter, colors, middle)

    @staticmethod
    def _magnetometer(painter, colors, middle):
        body = QtGui.QLinearGradient(middle - 46, 0, middle + 46, 0)
        for at, color in zip((0, .3, .7, 1), (colors.metal_stops[-1], colors.metal_stops[0],
                                              colors.metal_stops[1], colors.metal_stops[-1])):
            body.setColorAt(at, color)
        painter.setPen(QtGui.QPen(colors.outline, 1))
        painter.setBrush(body)
        painter.drawRect(QtCore.QRectF(middle - 46, 262, 92, 90))
        painter.drawEllipse(QtCore.QRectF(middle - 46, 252, 92, 20))
        painter.setBrush(colors.dewar_cavity)
        painter.drawEllipse(QtCore.QRectF(middle - 13, 258, 26, 8))

    @staticmethod
    def _rail(painter, colors, middle, carriage, at_top):
        painter.setPen(_round_pen(colors.metal_stops[-1], 5))
        painter.drawLine(QtCore.QPointF(middle - 22, 26), QtCore.QPointF(middle - 22, 172))
        painter.setPen(QtGui.QPen(colors.outline, 1))
        painter.setBrush(colors.metal_stops[1])
        painter.drawRoundedRect(QtCore.QRectF(middle - 29, carriage - 7, 38, 14), 3, 3)
        lamp = QtCore.QPointF(middle - 22, 24)
        if at_top:
            glow = QtGui.QColor(colors.teal)
            glow.setAlpha(70)
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(lamp, 10, 10)
        painter.setPen(QtGui.QPen(colors.teal if at_top else colors.muted, 1.5))
        painter.setBrush(colors.teal if at_top else colors.surface_strong)
        painter.drawEllipse(lamp, 5, 5)

    @staticmethod
    def _tube(painter, colors, middle, top, bottom):
        glass = QtGui.QLinearGradient(middle - 5, 0, middle + 5, 0)
        edge, clear = QtGui.QColor(colors.teal), QtGui.QColor(255, 255, 255, 150)
        edge.setAlpha(150)
        for at, color in ((0, edge), (.35, clear), (.6, clear), (1, edge)):
            glass.setColorAt(at, color)
        painter.setPen(QtGui.QPen(colors.outline, 1))
        painter.setBrush(glass)
        painter.drawRoundedRect(QtCore.QRectF(middle - 5, top, 10, max(1., bottom - top)), 2, 2)

    def _tray(self, painter, colors, under, known, live):
        corners = [self.tray_point(*corner, under) for corner in ((-.3, -.3), (10.8, -.3), (10.8, 9.2), (-.3, 9.2))]
        thickness = QtCore.QPointF(0, 9)
        painter.save()
        if not known:
            painter.setOpacity(.92 if live else .7)
        pen = QtGui.QPen(colors.outline, 1.2)
        if not known:
            pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(colors.metal_stops[-1])
        painter.drawPolygon([corners[0], corners[1], corners[1] + thickness, corners[0] + thickness])
        painter.drawPolygon([corners[1], corners[2], corners[2] + thickness, corners[1] + thickness])
        painter.setBrush(colors.surface_strong)
        painter.drawPolygon(corners)
        for cup in range(1, 101):
            center = self.tray_point(*tray_logical_position(cup), under)
            if cup == TRAY_CENTER_DROP_HOLE:
                painter.setPen(QtGui.QPen(colors.gold, 2.4))
                painter.setBrush(colors.dewar_cavity)
                painter.drawEllipse(center, 6.2, 3.8)
            else:
                painter.setPen(QtGui.QPen(colors.metal_stops[-1], .9))
                painter.setBrush(colors.metal_stops[0])
                painter.drawEllipse(center, 4.4, 2.6)
        painter.restore()
        if known:
            painter.setPen(QtGui.QPen(colors.teal, 2))
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QtCore.QPointF(self.width() / 2, 212), 11, 6.8)

    def _chevrons(self, painter, colors, at, way):
        for index in range(3):
            color = QtGui.QColor(colors.maroon)
            color.setAlphaF(.75 if self.still else .2 + .7 * max(0., math.cos(math.tau * (self._beat / 1.2 - index / 4))))
            painter.setPen(_round_pen(color, 2.4))
            tip = at + way * (index * 9)
            painter.drawLine(tip + QtCore.QPointF(-5, 5), tip)
            painter.drawLine(tip, tip + QtCore.QPointF(5, 5))

    def _captions(self, painter, colors, middle):
        font = QtGui.QFont(self.font())
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(colors.muted)
        left = QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter
        right = QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        painter.drawText(QtCore.QRectF(0, 15, middle - 36, 18), right, 'Top switch')
        painter.drawText(QtCore.QRectF(middle + 14, 60, 120, 18), left, 'Glass tube')
        painter.drawText(QtCore.QRectF(middle + 54, 300, 120, 18), left, 'Magnetometer')
