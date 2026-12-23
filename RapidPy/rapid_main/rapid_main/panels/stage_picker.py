"""The XY stage beside the changer list: one selection, shown on the tray and in the cup grid."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.panels.cup_grid import CupGrid
from rapid_main.panels.stage_map import MAROON, SELECTED, StageLegend, StageMap

_SIDE_BY_SIDE = 640  # px the stage and the grid need beside each other
_STACKED = 520  # px they need one above the other


class StagePicker(StageMap):
    """Click a cup for its menu, drag a box round several, Ctrl-click to add, Shift-click for a range."""

    picked = QtCore.Signal(object, object)  # cups, the cup under the pointer or None
    menu_requested = QtCore.Signal(object, QtCore.QPoint)
    MARK_FILL = None  # the filled amber cup is the one being measured
    MARK_PEN = QtGui.QPen(MAROON, 2., QtCore.Qt.PenStyle.DashLine)

    def __init__(self) -> None:
        super().__init__(None, interactive=True)
        self.setMinimumSize(1, 1)  # the splitter hides the stage when there is no room for it
        self.setAccessibleName("XY stage. Click a cup for its menu, or drag round several.")
        self._last = 100
        self._anchor: int | None = None
        self._from: QtCore.QPointF | None = None
        self._to: QtCore.QPointF | None = None
        self._kept: set[int] = set()
        self._opens_menu = False

    def set_tray(self, last: int, hole: int) -> None:
        self._last = last
        if hole in self._logical_positions:
            self.CENTER_DROP_HOLE = hole
        self.update()

    def _usable(self, cup: int | None) -> bool:
        return cup is not None and cup <= self._last and cup != self.CENTER_DROP_HOLE

    def _pick(self, cups, current: int | None = None) -> None:
        self.picked.emit({cup for cup in cups if self._usable(cup)}, current)

    def _ask(self, cup: int) -> None:
        if self.chosen():
            below = self._centers[cup] + QtCore.QPointF(0, self._cup_radius())
            self.menu_requested.emit(sorted(self.chosen()), self.mapToGlobal(below.toPoint()))

    def mousePressEvent(self, event) -> None:
        point, held = QtCore.QPointF(event.position()), event.modifiers()
        cup = self._cup_at(point)
        cup = cup if self._usable(cup) else None
        Key = QtCore.Qt.KeyboardModifier
        self.setFocus(QtCore.Qt.FocusReason.MouseFocusReason)
        if event.button() == QtCore.Qt.MouseButton.RightButton:
            if cup is not None:
                if cup not in self.chosen():
                    self._anchor = cup
                    self._pick({cup}, cup)
                self._ask(cup)
            return
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        adding = bool(held & Key.ControlModifier)
        self._from, self._to, self._opens_menu = point, None, False
        self._kept = set(self.chosen()) if adding else set()
        if cup is None:
            if not adding:
                self._pick(())
        elif held & Key.ShiftModifier and self._anchor is not None:
            low, high = sorted((self._anchor, cup))
            self._pick(self._kept | set(range(low, high + 1)), cup)
        elif adding:
            self._anchor = cup
            self._pick(self._kept ^ {cup}, cup)
        else:
            self._anchor, self._opens_menu = cup, True
            self._pick({cup}, cup)

    def mouseMoveEvent(self, event) -> None:
        point = QtCore.QPointF(event.position())
        if self._from is None or not event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            return
        if self._to is None and (point - self._from).manhattanLength() < QtWidgets.QApplication.startDragDistance():
            return
        self._to, self._opens_menu = point, False
        box = self._box()
        reach = self._cup_radius() * .5  # touching a cup's middle is enough
        box.adjust(-reach, -reach, reach, reach)
        self._pick(self._kept | {cup for cup, center in self._centers.items() if box.contains(center)})
        self.update()

    def mouseReleaseEvent(self, _event) -> None:
        opens = self._opens_menu
        self._from = self._to = None
        self._opens_menu = False
        self.update()
        if opens:
            self._ask(self._anchor)

    def mouseDoubleClickEvent(self, event) -> None:
        self.mousePressEvent(event)

    def _box(self) -> QtCore.QRectF:
        return QtCore.QRectF(self._from, self._to).normalized()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._from is None or self._to is None:
            return
        painter = QtGui.QPainter(self)
        fill = QtGui.QColor(SELECTED)
        fill.setAlpha(28)
        painter.setPen(QtGui.QPen(SELECTED, 1, QtCore.Qt.PenStyle.DashLine))
        painter.setBrush(fill)
        painter.drawRect(self._box())


class CupViews(QtWidgets.QSplitter):
    """The stage and the cup grid, side by side or stacked. The grid holds the shared selection."""

    menu_requested = QtCore.Signal(object, QtCore.QPoint)
    room_changed = QtCore.Signal(bool)  # whether the stage fits

    def __init__(self) -> None:
        super().__init__()
        self._room = True
        self.grid, self.stage = CupGrid(), StagePicker()
        self._wanted = self._tray = True
        self._side = QtWidgets.QWidget()
        self._side.setMinimumSize(1, 1)
        column = QtWidgets.QVBoxLayout(self._side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(self.stage, 1)
        legend = StageLegend()
        legend.setMinimumWidth(1)
        column.addWidget(legend)
        self.hint = QtWidgets.QLabel("Drag round cups to select them. Dashed: cups the next Add would fill.")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("font-size: 11px; color: #5F5154; background: transparent;")
        column.addWidget(self.hint)
        self.addWidget(self._side)
        self.addWidget(self.grid)
        self.setStretchFactor(0, 1)
        self.setStretchFactor(1, 1)
        self.setChildrenCollapsible(False)
        self.setHandleWidth(10)
        self.setMinimumHeight(160)
        self.stage.setFocusProxy(self.grid)  # Delete, Ctrl+A and the arrows work from either view
        self.stage.picked.connect(lambda cups, current: self.grid.select_cups(cups, current=current))
        self.grid.itemSelectionChanged.connect(lambda: self.stage.set_chosen(self.grid.selected_cups()))
        for view in (self.stage, self.grid):
            view.menu_requested.connect(self.menu_requested)

    def set_stage_wanted(self, wanted: bool) -> None:
        self._wanted = wanted
        self._fit()

    def set_tray(self, cups, holes, *, xy: bool) -> None:
        self._tray = xy and len(cups) <= len(self.stage._logical_positions)
        self.grid.set_tray(cups, holes)
        if self._tray:
            self.stage.set_tray(cups[-1], next(iter(holes), 0))
        self._fit()

    def set_samples(self, samples) -> None:
        self.grid.set_samples(samples)
        self.stage.set_cups({cup: held[0] for cup, held in samples.items()})

    def _fit(self) -> None:
        width, height = self.width(), self.height()
        beside = width >= _SIDE_BY_SIDE
        room = beside or height >= _STACKED
        self._side.setVisible(self._wanted and self._tray and room)
        if room != self._room:
            self._room = room
            self.room_changed.emit(room)
        way = QtCore.Qt.Orientation.Horizontal if beside else QtCore.Qt.Orientation.Vertical
        if way != self.orientation():
            self.setOrientation(way)
            half = (width if beside else height) // 2
            self.setSizes([half, half])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()
