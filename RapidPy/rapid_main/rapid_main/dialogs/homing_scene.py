"""A live 3D view of the lift and the XY tray while the motors home.

It draws only the motor readings it is given, in millimetres and to scale. Readings arrive a few
times a second, so the view runs a fraction of a second behind and moves from each reading to the
next. It never predicts. Counts from before homing are approximate, so the tray is drawn dashed
until its switches are found. The magnetometer, clamp and base plate are only illustrations.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import sys
import time

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from rapidpy_common.sample_tray import TRAY_CENTER_DROP_HOLE, TRAY_CUP_PITCH_IN, tray_logical_position
from rapidpy_common.twin_cutaway import resolve_twin_palette

TURNED = 200    # counts back from the lowest reading that show an axis has left its corner switch
PITCH = TRAY_CUP_PITCH_IN * 25.4        # mm between cups
CUP_DEPTH, CUP_RADIUS, TRAY_THICK = 22., 12.5, 25.     # mm, drawn sizes
TUBE_RADIUS, BORE_RADIUS, BODY_RADIUS = 8., 24., 110.  # mm, drawn sizes
BASE_Z, BASE_HALF, BODY_TOP = -75., 320., -150.        # mm, the fixed plate and the magnetometer
CUPS = np.array([tray_logical_position(cup) for cup in range(1, 101)])
CENTER = np.array(tray_logical_position(TRAY_CENTER_DROP_HOLE))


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
        return max(-4., min(15., column)), max(-4., min(13., row))

    def tip(self, counts):
        """Height of the tube's tip above the tray's top, mm. SampleBottom is the floor of a cup."""
        return (counts - self.tray_bottom) * 10 / self.counts_per_cm - CUP_DEPTH


class Playback:
    """One axis: its readings with their times, played back slightly late so motion is even."""

    def __init__(self):
        self.points, self.gaps = deque(maxlen=600), deque(maxlen=9)

    def add(self, at, value):
        if self.points:
            before, held = self.points[-1]
            at = max(at, before)
            if at - before > .8:            # it stood still, or no reading came: don't smear the move over the gap
                self.points.append((at - .2, held))
            else:
                self.gaps.append(at - before)
        self.points.append((at, value))

    def settle(self, at, value):
        """Glide to a value the switches have just made exact."""
        if self.points:
            self.points.append((max(at, self.points[-1][0]), self.points[-1][1]))
            at = self.points[-1][0] + .5
        self.points.append((at, value))

    @property
    def delay(self):
        return min(.6, max(.08, 1.25 * max(self.gaps))) if self.gaps else .2

    def value(self, now):
        when = now - self.delay
        if when <= self.points[0][0]:
            return float(self.points[0][1])
        for (start, low), (end, high) in zip(reversed(list(self.points)[:-1]), reversed(list(self.points)[1:])):
            if start <= when:
                if when >= end or end == start:
                    return float(high)
                return low + (high - low) * (when - start) / (end - start)
        return float(self.points[-1][1])


class HomingState:
    """Follows homing: 'opening', 'lift', 'corner', 'center', then 'done'. Never predicts a position."""
    ORDER = ('opening', 'lift', 'corner', 'center', 'done')

    def __init__(self, layout):
        self.layout, self.stage, self.ended = layout, 'opening', ''
        self.values, self._lowest = {}, {}
        self.clock, self.played, self.last_reading = time.monotonic, {}, None
        self.trail = deque(maxlen=600)      # every (x, y) read

    def _play(self, what):
        return self.played.setdefault(what, Playback())

    def track(self, what, value):
        if self.ended or self.stage == 'done':
            return
        if what == 'stage':
            self.stage = {'lift': 'lift', 'xy': 'corner'}[value]
            if value == 'xy':
                self.values['lift'] = 0
                self._play('lift').settle(self.clock(), 0)
            return
        self.values[what] = value
        self.last_reading = self.clock()
        self._play(what).add(self.last_reading, value)
        if what == 'y' and 'x' in self.values:      # X is read just before Y
            self.trail.append((self.values['x'], self.values['y']))
        if what != 'lift' and self.stage == 'corner':
            low = self._lowest[what] = min(value, self._lowest.get(what, value))
            if value > low + TURNED:
                self.stage = 'center'

    def finish(self):
        self.stage = 'done'
        now = self.clock()
        self.values['lift'] = 0
        self._play('lift').settle(now, 0)
        if self.layout.tray:
            home = self.layout.home
            if self.trail:                  # the switches give the true zero, so correct the path too
                off = home[0] - self.trail[-1][0], home[1] - self.trail[-1][1]
                self.trail = deque(((x + off[0], y + off[1]) for x, y in self.trail), maxlen=600)
            for name, value in zip('xy', home):
                self.values[name] = value
                self._play(name).settle(now, value)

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


class Camera:
    """Perspective from ``distance`` mm around a point on the tube's axis."""

    def __init__(self, azimuth, elevation, distance, height, width, tall):
        a, e = math.radians(azimuth), math.radians(elevation)
        self.right = np.array([math.cos(a), math.sin(a), 0.])
        self.forward = np.array([-math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), -math.sin(e)])
        self.up = np.cross(self.right, self.forward)
        self.right_angle = math.cos(e)      # 1 from the side, 0 from straight above
        self.distance, self.target = distance, np.array([0., 0., height])
        self.focal, self.middle = 1.9 * tall, np.array([width / 2, tall / 2])

    def project(self, points):
        """(n, 3) mm to (n, 2) pixels."""
        away = np.asarray(points, float) - self.target
        depth = np.maximum(self.distance + away @ self.forward, self.distance * .05)
        flat = np.stack((away @ self.right, -(away @ self.up)), axis=-1)
        return self.middle + flat * (self.focal / depth)[..., None]

    def facing(self, normal):
        """How squarely a side of the tray faces the viewer; negative is hidden."""
        return -float(self.forward @ np.asarray(normal, float))


def _polygon(points):
    return QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in points])


def _circle(radius, z, steps=28, center=(0., 0.)):
    turn = np.linspace(0, math.tau, steps, endpoint=False)
    return np.stack((center[0] + radius * np.cos(turn), center[1] + radius * np.sin(turn), np.full(steps, z)), axis=1)


def _faded(color, alpha):
    color = QtGui.QColor(color)
    color.setAlphaF(max(0., min(1., alpha)))
    return color


def _round_pen(color, width):
    return QtGui.QPen(color, width, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap)


class HomingScene(QtWidgets.QWidget):
    """The fixed glass tube, the tray that moves under it, and the magnetometer below, to scale."""
    VIEWS = {'3D': (-32., 27.), 'Front': (0., 6.), 'Above': (0., 88.)}

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state, self._shown, self._beat, self.fault = state, {}, 0., ''
        self.azimuth, self.elevation = self.VIEWS['3D']
        self.zoom, self._frame, self._grab = 1., None, None
        self.setFixedSize(600, 440)
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName('Live 3D view of the glass tube and the sample tray')
        self.setToolTip('Drag to turn. Scroll to zoom. Double-click for the first view.')
        self.still = self.style().styleHint(QtWidgets.QStyle.StyleHint.SH_Widget_Animation_Duration) == 0
        self._clock = QtCore.QElapsedTimer()
        self._clock.start()
        self._timer = QtCore.QTimer(self, interval=33)
        self._timer.timeout.connect(self._tick)

    # ── viewing ──────────────────────────────────────────────────────────────
    def look(self, name):
        self.azimuth, self.elevation = self.VIEWS[name]
        self.zoom = 1.
        self.update()

    def mousePressEvent(self, event):
        self._grab = event.position()
        self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._grab is None:
            return
        moved, self._grab = event.position() - self._grab, event.position()
        self.azimuth = (self.azimuth - moved.x() * .4 + 180) % 360 - 180
        self.elevation = max(4., min(88., self.elevation + moved.y() * .3))
        self.update()

    def mouseReleaseEvent(self, _event):
        self._grab = None
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, _event):
        self.look('3D')

    def wheelEvent(self, event):
        self.zoom = max(.5, min(4., self.zoom * 1.0015 ** event.angleDelta().y()))
        event.accept()
        self.update()

    # ── time ─────────────────────────────────────────────────────────────────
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
        now = self.state.clock()
        for name, value in self.state.values.items():
            played = self.state.played.get(name)
            self._shown[name] = float(value) if self.still or not played else played.value(now)
        self._beat = 0. if self.still else (self._beat + seconds) % 1.2
        wanted = np.array(self.framing(self.tip()))
        share = 1. if self.still or self._frame is None else 1 - math.exp(-seconds / .35)
        self._frame = wanted if self._frame is None else self._frame + (wanted - self._frame) * share
        self.update()

    def tip(self):
        return self.state.layout.tip(min(0., self._shown.get('lift', 0.)))

    @staticmethod
    def framing(tip):
        """(height looked at, distance) that keeps the tray and the tube's tip in view."""
        low, high = min(BODY_TOP - 40, tip - 60), 170.
        return (low + high) / 2, max(1450., 2.35 * (high - low))

    # ── drawing ──────────────────────────────────────────────────────────────
    def paintEvent(self, _event):
        with QtGui.QPainter(self) as painter:
            try:
                self._paint(painter)
            except Exception as exc:   # a drawing fault must not end the app while motors move
                self._timer.stop()
                if not self.fault:
                    print(f'Homing picture stopped: {exc!r}', file=sys.stderr)
                self.fault = repr(exc)

    def camera(self):
        height, distance = self._frame if self._frame is not None else self.framing(self.tip())
        return Camera(self.azimuth, self.elevation, distance / self.zoom, height, self.width(), self.height())

    def under(self):
        layout = self.state.layout
        return np.array(layout.under_tube(self._shown.get('x', layout.home[0]), self._shown.get('y', layout.home[1])))

    @staticmethod
    def place(cells, under):
        """Tray columns and rows to mm, with ``under`` on the tube's axis. Row 1 is at the back, as on the tray map."""
        away = (np.atleast_2d(cells) - under) * PITCH
        away[:, 1] *= -1
        return away

    def _paint(self, painter):
        state, layout, colors, view = self.state, self.state.layout, resolve_twin_palette(self.palette()), self.camera()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        area = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        back = QtGui.QLinearGradient(area.topLeft(), area.bottomLeft())
        back.setColorAt(0, colors.canvas_top)
        back.setColorAt(1, colors.canvas_bottom)
        painter.setPen(QtGui.QPen(colors.border, 1))
        painter.setBrush(back)
        painter.drawRoundedRect(area, 10, 10)
        clip = QtGui.QPainterPath()
        clip.addRoundedRect(area.adjusted(1, 1, -1, -1), 9, 9)
        painter.setClipPath(clip)

        # Far to near. The viewer is always above the tray, so what is below it is drawn first.
        tip, under = self.tip(), self.under() if layout.tray else None
        self._magnetometer(painter, colors, view)
        if tip < BASE_Z:
            self._tube(painter, colors, view, tip, BASE_Z)
        self._base(painter, colors, view, under)
        if tip < 0:
            self._tube(painter, colors, view, max(tip, BASE_Z), 0)
        if under is not None:
            self._tray(painter, colors, view, under, state.stage == 'done', 'x' in state.values)
            self._trail(painter, colors, view)
        self._target(painter, colors, view, tip)
        self._tube(painter, colors, view, max(tip, 0.), layout.tip(0) - layout.tip(layout.deepest) + tip + 60)
        self._gauge(painter, colors)
        self._captions(painter, colors, view)

    @staticmethod
    def _magnetometer(painter, colors, view):
        low = -1500.
        body = view.project(np.concatenate((_circle(BODY_RADIUS, BODY_TOP), _circle(BODY_RADIUS, low))))
        left, right = body[:, 0].min(), body[:, 0].max()
        shade = QtGui.QLinearGradient(left, 0, right, 0)
        for at, color in zip((0, .3, .7, 1), (colors.metal_stops[-1], colors.metal_stops[0],
                                              colors.metal_stops[1], colors.metal_stops[-1])):
            shade.setColorAt(at, _faded(color, .8))
        painter.setPen(QtGui.QPen(colors.outline, 1))
        painter.setBrush(shade)
        turn = np.argsort(body[:28, 0])
        left_edge, right_edge = turn[0], turn[-1]
        painter.drawPolygon(_polygon([body[left_edge], body[right_edge], body[28 + right_edge], body[28 + left_edge]]))
        painter.setBrush(colors.metal_stops[0])
        painter.drawPolygon(_polygon(body[:28]))
        # The bore is cut open, so the tube stays visible inside it.
        bore = view.project(np.concatenate((_circle(BORE_RADIUS, BODY_TOP), _circle(BORE_RADIUS, low))))
        turn = np.argsort(bore[:28, 0])
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(_faded(colors.dewar_cavity, .55))
        painter.drawPolygon(_polygon([bore[turn[0]], bore[turn[-1]], bore[28 + turn[-1]], bore[28 + turn[0]]]))
        painter.setBrush(colors.dewar_cavity)
        painter.drawPolygon(_polygon(bore[:28]))

    def _base(self, painter, colors, view, under):
        """A fixed plate. The tray slides over it and drops its shadow on it."""
        h = BASE_HALF
        plate = QtGui.QPainterPath()
        plate.addPolygon(_polygon(view.project([(-h, -h, BASE_Z), (h, -h, BASE_Z), (h, h, BASE_Z), (-h, h, BASE_Z)])))
        plate.closeSubpath()
        opening = QtGui.QPainterPath()
        opening.addPolygon(_polygon(view.project(_circle(48, BASE_Z))))
        opening.closeSubpath()
        plate = plate.subtracted(opening)
        painter.setPen(QtGui.QPen(_faded(colors.outline, .5), 1))
        painter.setBrush(_faded(colors.surface, .55))
        painter.drawPath(plate)
        painter.save()
        painter.setClipPath(plate, QtCore.Qt.ClipOperation.IntersectClip)
        painter.setPen(QtGui.QPen(_faded(colors.muted, .28), 1))
        for at in np.arange(-h + 70, h, 100):
            for ends in (((at, -h, BASE_Z), (at, h, BASE_Z)), ((-h, at, BASE_Z), (h, at, BASE_Z))):
                painter.drawLine(*_polygon(view.project(ends)))
        if under is not None:
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            for grow, alpha in ((.35, .05), (.15, .07), (-.05, .09)):
                edge = self._outline(under, grow)
                painter.setBrush(QtGui.QColor(0, 0, 0, round(255 * alpha)))
                painter.drawPolygon(_polygon(view.project(np.column_stack((edge + (14, -14), np.full(4, BASE_Z))))))
        painter.restore()

    def _outline(self, under, grow=0.):
        return self.place([(-.3 - grow, -.3 - grow), (10.8 + grow, -.3 - grow),
                           (10.8 + grow, 9.2 + grow), (-.3 - grow, 9.2 + grow)], under)

    def _tray(self, painter, colors, view, under, known, live):
        edge = self._outline(under)
        top = view.project(np.column_stack((edge, np.zeros(4))))
        low = view.project(np.column_stack((edge, np.full(4, -TRAY_THICK))))
        painter.save()
        if not known:
            painter.setOpacity(.93 if live else .75)
        pen = QtGui.QPen(colors.outline, 1.2)
        if not known:
            pen.setStyle(QtCore.Qt.PenStyle.DashLine)
        for side, normal in enumerate(((0, 1, 0), (1, 0, 0), (0, -1, 0), (-1, 0, 0))):
            light = view.facing(normal)
            if light > 0:
                after = (side + 1) % 4
                painter.setPen(pen)
                painter.setBrush(colors.metal_stops[-1].lighter(100 + round(35 * light)))
                painter.drawPolygon(_polygon([top[side], top[after], low[after], low[side]]))
        shine = QtGui.QLinearGradient(*top[0], *top[2])
        shine.setColorAt(0, colors.surface_strong)
        shine.setColorAt(1, colors.metal_stops[0])
        painter.setPen(pen)
        painter.setBrush(shine)
        painter.drawPolygon(_polygon(top))

        centers = self.place(CUPS, under)
        rim = _circle(CUP_RADIUS, 0., 18)
        def rings(size, z):
            flat = (centers[:, None, :] + rim[None, :, :2] * size).reshape(-1, 2)
            return view.project(np.column_stack((flat, np.full(len(flat), z)))).reshape(100, 18, 2)
        rims, floors = rings(1., 0.), rings(.86, -CUP_DEPTH)
        for cup in np.argsort(-(centers @ view.forward[:2])):
            hole = cup + 1 == TRAY_CENTER_DROP_HOLE
            outline = _polygon(rims[cup])
            painter.setPen(QtGui.QPen(colors.gold, 2.6) if hole else QtGui.QPen(colors.metal_stops[-1], 1))
            painter.setBrush(colors.dewar_cavity if hole else colors.metal_stops[-1])
            painter.drawPolygon(outline)
            if hole:
                continue
            well, inside = QtGui.QPainterPath(), QtGui.QPainterPath()
            well.addPolygon(outline)
            inside.addPolygon(_polygon(floors[cup]))
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(colors.metal_stops[1])
            painter.drawPath(well.intersected(inside))
        painter.restore()

    def _trail(self, painter, colors, view):
        """Where the center hole has been. Each dot is a motor reading."""
        layout = self.state.layout
        if len(self.state.trail) < 2:
            return
        under = np.array([layout.under_tube(x, y) for x, y in self.state.trail])
        path = (CENTER - under) * PITCH * (1, -1)
        points = _polygon(view.project(np.column_stack((path, np.ones(len(path))))))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.setPen(_round_pen(_faded(colors.maroon, .45), 1.6))
        painter.drawPolyline(points)
        painter.setPen(_round_pen(_faded(colors.maroon, .8), 3.6))
        painter.drawPoints(points)

    @staticmethod
    def _target(painter, colors, view, tip):
        """The place right below the tube, which the center hole has to reach."""
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.setPen(QtGui.QPen(colors.teal, 2))
        painter.drawPolygon(_polygon(view.project(_circle(19, 1.))))
        if tip > 0:
            painter.setPen(QtGui.QPen(_faded(colors.teal, .8), 1.2, QtCore.Qt.PenStyle.DotLine))
            painter.drawLine(*_polygon(view.project([(0, 0, 1), (0, 0, tip)])))

    @staticmethod
    def _tube(painter, colors, view, low, high):
        """Glass from ``low`` to ``high`` mm."""
        if high - low < .5:
            return
        # Seen from above, the tube points at the viewer and would cover the tray. Show its lower end.
        shown = min(high, low + max(45., 1700. * view.right_angle ** 3))
        ends = view.project([(0, 0, low), (0, 0, shown)])
        rings = [view.project(_circle(TUBE_RADIUS, z, 20)) for z in (low, shown)]
        half = [np.ptp(ring[:, 0]) / 2 for ring in rings]
        (x0, y0), (x1, y1) = ends
        glass = QtGui.QLinearGradient(x0 - half[0], 0, x0 + half[0], 0)
        for at, color in ((0, _faded(colors.teal, .75)), (.3, QtGui.QColor(255, 255, 255, 190)),
                          (.6, QtGui.QColor(255, 255, 255, 90)), (1, _faded(colors.teal, .75))):
            glass.setColorAt(at, color)
        painter.setPen(QtGui.QPen(colors.outline, 1))
        painter.setBrush(glass)
        if abs(y1 - y0) + abs(x1 - x0) > 1:
            painter.drawPolygon(_polygon([(x0 - half[0], y0), (x0 + half[0], y0), (x1 + half[1], y1), (x1 - half[1], y1)]))
        painter.drawPolygon(_polygon(rings[0]))

    def _gauge(self, painter, colors):
        """Lift height on a straight scale, from the top switch down to the lowest position."""
        layout = self.state.layout
        x, top, tall = 30., 46., self.height() - 92.
        reach = layout.tip(0) - layout.tip(layout.deepest)
        depth = max(0., -self._shown.get('lift', 0.)) * 10 / layout.counts_per_cm
        def y(mm):
            return top + tall * min(1., mm / reach)
        small = QtGui.QFont(self.font())
        small.setPixelSize(11)
        painter.setFont(small)
        painter.setPen(_round_pen(_faded(colors.muted, .45), 4))
        painter.drawLine(QtCore.QPointF(x, top), QtCore.QPointF(x, top + tall))
        painter.setPen(QtGui.QPen(colors.muted, 1))
        for mm in np.arange(0, reach + 1, 200):
            painter.drawLine(QtCore.QPointF(x + 5, y(mm)), QtCore.QPointF(x + 10, y(mm)))
            painter.drawText(QtCore.QPointF(x + 14, y(mm) + 4), f'{mm / 10:.0f}' + (' cm' if mm == 0 else ''))
        tray = y(layout.tip(0))
        painter.setPen(QtGui.QPen(colors.gold, 2.4))
        painter.drawLine(QtCore.QPointF(x - 9, tray), QtCore.QPointF(x + 5, tray))
        home = self.state.progress('lift') == 'done'
        painter.setPen(QtGui.QPen(colors.outline, 1))
        painter.setBrush(colors.teal if home else colors.surface_strong)
        painter.drawEllipse(QtCore.QPointF(x, top - 14), 5, 5)
        if 'lift' in self._shown:
            painter.setBrush(colors.teal if home else colors.maroon)
            painter.drawEllipse(QtCore.QPointF(x, y(depth)), 6, 6)
            if self.state.progress('lift') == 'active' and not self.state.ended:
                self._chevrons(painter, colors, QtCore.QPointF(x, max(top + 4, y(depth) - 14)))
        painter.setPen(colors.muted)
        painter.drawText(QtCore.QPointF(x + 12, top - 10), 'Top switch')

    def _chevrons(self, painter, colors, at):
        for index in range(3):
            glow = .75 if self.still else .2 + .7 * max(0., math.cos(math.tau * (self._beat / 1.2 - index / 4)))
            painter.setPen(_round_pen(_faded(colors.maroon, glow), 2.2))
            tip = at - QtCore.QPointF(0, index * 8)
            painter.drawPolyline([tip + QtCore.QPointF(-5, 5), tip, tip + QtCore.QPointF(5, 5)])

    def _captions(self, painter, colors, view):
        font = QtGui.QFont(self.font())
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(colors.muted)
        tube = view.project([(0, 0, max(self.tip(), 0) + 85)])[0]
        if self.elevation < 60:
            painter.drawText(QtCore.QPointF(tube[0] + 12, max(20., tube[1])), 'Glass tube')
            body = view.project([(0, 0, BODY_TOP - 25)])[0]
            side = view.project(_circle(BODY_RADIUS, BODY_TOP - 25))[:, 0].max()
            painter.drawText(QtCore.QPointF(side + 8, min(self.height() - 12., body[1] + 14)), 'Magnetometer')
        note = self._note()
        if note:
            painter.drawText(QtCore.QRectF(0, self.height() - 26, self.width() - 12, 18),
                             QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter, note)

    def _note(self):
        state = self.state
        if state.ended:
            return 'Stopped. This is the last reading.'
        if state.stage == 'done' or state.last_reading is None:
            return ''
        waited = state.clock() - state.last_reading
        return f'No motor reading for {waited:.0f} s' if waited > 1.5 else 'Following the motors'
