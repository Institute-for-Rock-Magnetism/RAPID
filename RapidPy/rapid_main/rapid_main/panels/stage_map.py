"""Plan view of the sample changer: the XY tray or a stretch of the chain."""
from __future__ import annotations

import math

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.panels.twin_presenter import TwinPresenter, axis_view
from rapid_main.twin.model import Axis, ChangerKind
from rapidpy_common.sample_tray import (
    TRAY_CENTER_DROP_HOLE, TRAY_GRID_COLS, TRAY_GRID_ROWS, tray_logical_position,
)

MAROON, INK, MUTED = QtGui.QColor("#7A0219"), QtGui.QColor("#2b2326"), QtGui.QColor("#7A6A6E")
ACTIVE = QtGui.QColor("#ffc56d")
EMPTY_FILL, EMPTY_EDGE = QtGui.QColor("#EFE8E4"), QtGui.QColor("#CDBFBB")
DONE, FAILED = QtGui.QColor("#0F766E"), QtGui.QColor("#B91C1C")
LOADED = QtGui.QColor("#E3C0B4")
# Queue status -> (fill, number colour). Anything else in the list is still to be measured.
_STATUS = {"Done": (DONE, QtGui.QColor("white")), "Error": (FAILED, QtGui.QColor("white")),
           "Aborted": (FAILED, QtGui.QColor("white")), "Interrupted": (FAILED, QtGui.QColor("white")),
           "Skipped": (QtGui.QColor("#C9C2C0"), INK), "Running": (ACTIVE, INK)}
LEGEND = (("To measure", LOADED), ("Measuring", ACTIVE), ("Measured", DONE), ("Problem", FAILED))


def fit_stage(slots) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    """Least-squares plane from motor counts to tray coordinates, or ``None`` without a usable calibration."""
    points = [(slot.raw_xy, tray_logical_position(slot.number)) for slot in slots
              if slot.raw_xy is not None and 1 <= slot.number <= TRAY_GRID_COLS * TRAY_GRID_ROWS]
    if len(points) < 3:
        return None
    mean_x = sum(raw[0] for raw, _ in points) / len(points)
    mean_y = sum(raw[1] for raw, _ in points) / len(points)
    xx = sum((raw[0] - mean_x) ** 2 for raw, _ in points)
    yy = sum((raw[1] - mean_y) ** 2 for raw, _ in points)
    xy = sum((raw[0] - mean_x) * (raw[1] - mean_y) for raw, _ in points)
    determinant = xx * yy - xy * xy
    if not determinant > 1e-9 * max(xx, yy, 1.) ** 2:
        return None
    planes = []
    for part in (0, 1):
        mean = sum(logical[part] for _, logical in points) / len(points)
        x_sum = sum((raw[0] - mean_x) * (logical[part] - mean) for raw, logical in points)
        y_sum = sum((raw[1] - mean_y) * (logical[part] - mean) for raw, logical in points)
        a = (x_sum * yy - y_sum * xy) / determinant
        b = (y_sum * xx - x_sum * xy) / determinant
        planes.append((a, b, mean - a * mean_x - b * mean_y))
    return planes[0], planes[1]


class StageMap(QtWidgets.QWidget):
    """Draw the changer with the queued specimens, the active cup and the live stage position."""

    def __init__(self, presenter: TwinPresenter, parent=None, *, compact: bool = False) -> None:
        super().__init__(parent)
        self._presenter, self._compact = presenter, compact
        self._cups: dict[int, tuple[str, str]] = {}
        self._state: tuple | None = None
        self._signature: tuple | None = None
        self._fit_key: tuple | None = None
        self._fit = None
        self._centers: dict[int, QtCore.QPointF] = {}
        self._radius = 0.
        if compact:
            self.setFixedSize(94, 78)
            self.setAccessibleName("Source cup")
        else:
            self.setMinimumSize(280, 250)
            self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
            self.setAccessibleName("Sample changer plan view")
            self.setMouseTracking(True)
        self._place_cups()
        presenter.view_changed.connect(self._on_view_changed)
        presenter.unavailable_changed.connect(lambda *_: self.update())

    # Data --------------------------------------------------------------------
    def set_cups(self, cups: dict[int, tuple[str, str]]) -> None:
        """Show queued specimens as ``{cup: (name, queue status)}``."""
        if cups != self._cups:
            self._cups = dict(cups)
            self.update()

    def show_state(self, cup, phase: str, station) -> None:
        """Mark the queue's active cup, independent of where the stage is."""
        xy = station.use_xy_table is not False
        drop = station.hole_slot or TRAY_CENTER_DROP_HOLE
        state = (cup, phase if cup else "", xy, drop, station.controller.get("slot_max"))
        if state == self._state:
            return
        self._state = state
        if cup:
            number, specimen = cup
            description = f"Cup {number} · {specimen} · {phase.replace('_', ' ').capitalize()}"
        else:
            description = "No active queue cup"
        self.setAccessibleDescription(description)
        self.update()

    def _changer(self):
        view = self._presenter.view
        if view is None or self._presenter.unavailable:
            return None, None
        return view.snapshot.geometry.changer, view.snapshot.changer

    def observed_cup(self) -> int | None:
        _, reading = self._changer()
        return None if reading is None else reading.observed_slot

    def requested_cup(self) -> int | None:
        _, reading = self._changer()
        return None if reading is None else reading.requested_slot

    def is_chain(self) -> bool:
        geometry, _ = self._changer()
        if geometry is not None and geometry.kind is not ChangerKind.TRAY:
            return geometry.kind is ChangerKind.CHAIN or (self._state is not None and not self._state[2])
        return geometry is None and self._state is not None and not self._state[2]

    def stage_point(self) -> tuple[float, float] | None:
        """Live X/Y motor readback in tray coordinates."""
        geometry, _ = self._changer()
        if geometry is None:
            return None
        key = (self._presenter.view.snapshot.epoch, self._presenter.view.snapshot.geometry.revision)
        if key != self._fit_key:
            self._fit_key, self._fit = key, fit_stage(geometry.slots)
        axes = [axis_view(self._presenter.view, axis) for axis in (Axis.X, Axis.Y)]
        if self._fit is None or any(axis is None or axis.last_readback_raw is None for axis in axes):
            return None
        x, y = (axis.last_readback_raw for axis in axes)
        point = tuple(a * x + b * y + c for a, b, c in self._fit)
        return point if all(math.isfinite(value) for value in point) else None

    def _on_view_changed(self, _view) -> None:
        if not self.isVisible():
            return
        point = None if self._compact else self.stage_point()
        signature = (self.observed_cup(), self.requested_cup(), self.is_chain(),
                     None if point is None else tuple(round(value, 2) for value in point))
        if signature != self._signature:
            self._signature = signature
            self.update()

    # Drawing -----------------------------------------------------------------
    def _scale(self) -> tuple[float, float, float]:
        margin = 7. if self._compact else 14.
        columns, rows = TRAY_GRID_COLS + .5, (TRAY_GRID_ROWS - 1) * .88 + 1.
        pitch = min((self.width() - 2 * margin) / columns, (self.height() - 2 * margin) / rows)
        return pitch, (self.width() - columns * pitch) / 2, (self.height() - rows * pitch) / 2

    def _place_cups(self) -> None:
        pitch, left, top = self._scale()
        self._radius = pitch * .39
        self._centers = {}
        for hole in range(1, TRAY_GRID_COLS * TRAY_GRID_ROWS + 1):
            x, y = tray_logical_position(hole)
            self._centers[hole] = QtCore.QPointF(left + x * pitch, top + y * pitch)

    def resizeEvent(self, event) -> None:
        self._place_cups()
        super().resizeEvent(event)

    def _cup_at(self, point: QtCore.QPointF) -> int | None:
        reach = self._radius * 1.2
        return next((hole for hole, center in self._centers.items()
                     if (center - point).manhattanLength() <= reach * 1.4
                     and math.hypot(center.x() - point.x(), center.y() - point.y()) <= reach), None)

    def event(self, event) -> bool:
        if event.type() == QtCore.QEvent.Type.ToolTip and not self._compact and not self.is_chain():
            hole = self._cup_at(QtCore.QPointF(event.pos()))
            if hole is not None:
                QtWidgets.QToolTip.showText(event.globalPos(), self._cup_text(hole), self)
                return True
            QtWidgets.QToolTip.hideText()
        return super().event(event)

    def _cup_text(self, hole: int) -> str:
        if hole == self._drop():
            return f"Cup {hole} · open hole, always empty"
        name, status = self._cups.get(hole, ("", ""))
        return f"Cup {hole} · {name} · {status}" if name else f"Cup {hole} · empty"

    def _drop(self) -> int:
        return TRAY_CENTER_DROP_HOLE if self._state is None else self._state[3]

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        plate = QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        fill = QtGui.QLinearGradient(plate.topLeft(), plate.bottomRight())
        fill.setColorAt(0, QtGui.QColor("#FFFDFB"))
        fill.setColorAt(1, QtGui.QColor("#F3ECE8"))
        painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 46), 1))
        painter.setBrush(fill)
        radius = 8 if self._compact else 12
        painter.drawRoundedRect(plate, radius, radius)
        if self.is_chain():
            self._paint_chain(painter)
        else:
            self._paint_tray(painter)

    def _paint_tray(self, painter: QtGui.QPainter) -> None:
        active = self._state[0][0] if self._state and self._state[0] else None
        drop, observed, requested = self._drop(), self.observed_cup(), self.requested_cup()
        radius = self._radius
        font = painter.font()
        font.setPixelSize(max(8, round(radius * .88)))
        font.setWeight(QtGui.QFont.Weight.DemiBold)
        painter.setFont(font)
        for hole, center in self._centers.items():
            number = INK if hole in self._cups else MUTED
            if hole == drop:
                painter.setPen(QtGui.QPen(QtGui.QColor("#4A3136"), 1))
                painter.setBrush(QtGui.QColor("#3A262B"))
                number = QtGui.QColor("#E8DBD7")
            elif hole == active:
                painter.setPen(QtGui.QPen(MAROON, 1 if self._compact else 1.6))
                painter.setBrush(ACTIVE)
                number = INK
            elif hole in self._cups:
                color, number = _STATUS.get(self._cups[hole][1], (LOADED, INK))
                painter.setPen(QtGui.QPen(color.darker(125), 1))
                painter.setBrush(color)
            else:
                painter.setPen(QtGui.QPen(EMPTY_EDGE, .8 if self._compact else 1))
                painter.setBrush(EMPTY_FILL)
            painter.drawEllipse(center, radius, radius)
            if not self._compact:
                painter.setPen(number)
                painter.drawText(QtCore.QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius),
                                 QtCore.Qt.AlignmentFlag.AlignCenter, str(hole))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        gap = 1.6 if self._compact else 3.2
        if observed in self._centers:
            painter.setPen(QtGui.QPen(MAROON, 1.6 if self._compact else 2.6))
            painter.drawEllipse(self._centers[observed], radius + gap, radius + gap)
        if requested in self._centers and requested != observed:
            painter.setPen(QtGui.QPen(QtGui.QColor("#B7791F"), 1.4 if self._compact else 2.2,
                                      QtCore.Qt.PenStyle.DotLine))
            painter.drawEllipse(self._centers[requested], radius + gap, radius + gap)
        point = None if self._compact else self.stage_point()
        if point is not None:
            pitch, left, top = self._scale()
            center = QtCore.QPointF(left + point[0] * pitch, top + point[1] * pitch)
            painter.setClipRect(self.rect().adjusted(2, 2, -2, -2))
            painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 150), 1.2))
            reach, inner = radius * 2.1, radius + gap
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                direction = QtCore.QPointF(dx, dy)
                painter.drawLine(center + direction * inner, center + direction * reach)

    def _paint_chain(self, painter: QtGui.QPainter) -> None:
        geometry, _ = self._changer()
        bounds = getattr(geometry, "slot_bounds", None) or (1, (self._state and self._state[4]) or 200)
        low, span = bounds[0], max(1, bounds[1] - bounds[0] + 1)
        active = self._state[0][0] if self._state and self._state[0] else None
        observed = self.observed_cup()
        anchor = observed or active or low
        shown = 5 if self._compact else 11
        pitch = (self.width() - 16) / shown
        radius = min(pitch * .4, self.height() * .2)
        y = self.height() / 2
        painter.setPen(QtGui.QPen(MUTED, 1))
        painter.drawLine(QtCore.QPointF(8, y), QtCore.QPointF(self.width() - 8, y))
        font = painter.font()
        font.setPixelSize(max(8, min(13, round(radius * .8))))
        painter.setFont(font)
        for index in range(shown):
            slot = low + (anchor - low + index - shown // 2) % span
            center = QtCore.QPointF(8 + pitch * (index + .5), y)
            color, number = EMPTY_FILL, MUTED
            if slot == active:
                color, number = ACTIVE, INK
            elif slot in self._cups:
                color, number = _STATUS.get(self._cups[slot][1], (LOADED, INK))
            painter.setPen(QtGui.QPen(MAROON if slot == observed else EMPTY_EDGE, 2.2 if slot == observed else 1))
            painter.setBrush(color)
            painter.drawEllipse(center, radius, radius)
            painter.setPen(number)
            painter.drawText(QtCore.QRectF(center.x() - pitch / 2, y - radius, pitch, 2 * radius),
                             QtCore.Qt.AlignmentFlag.AlignCenter, str(slot))


class StageLegend(QtWidgets.QWidget):
    """Colour key for the queue states drawn on the map."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(20)
        self.setAccessibleName("Colours: " + ", ".join(text for text, _ in LEGEND))

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = QtGui.QFontMetricsF(font)
        x = 2.
        for text, color in LEGEND:
            painter.setPen(QtGui.QPen(color.darker(125), 1))
            painter.setBrush(color)
            painter.drawEllipse(QtCore.QPointF(x + 5, 10), 4.5, 4.5)
            painter.setPen(INK)
            width = metrics.horizontalAdvance(text)
            painter.drawText(QtCore.QRectF(x + 14, 0, width + 4, 20), QtCore.Qt.AlignmentFlag.AlignVCenter, text)
            x += width + 26
