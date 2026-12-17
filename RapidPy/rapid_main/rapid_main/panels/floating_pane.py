"""A movable, resizable pane that floats inside the RAPID window."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from rapidpy_common.tiling import TrafficLight

_SHADOW = 9  # soft shadow outside the visible frame; also the resize grip
_HEADER = 32
_VISIBLE = 80  # a dragged pane keeps at least this much of its title bar in view


class _Header(QtWidgets.QWidget):
    """Title bar: drag to move the pane."""

    def __init__(self, pane: "FloatingPane", title: str) -> None:
        super().__init__(pane)
        self._pane = pane
        self._grab: QtCore.QPoint | None = None
        self.setObjectName("floatingPaneHeader")
        self.setFixedHeight(_HEADER)
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(11, 0, 11, 0)
        self.close_button = TrafficLight("close", f"Close {title}")
        self.close_button.active = True
        self.close_button.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
        self.close_button.clicked.connect(pane.close_pane)
        self.title = QtWidgets.QLabel(title)
        self.title.setStyleSheet("color: #2b2326; font-size: 12px; font-weight: 650; background: transparent;")
        self.title.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.close_button)
        row.addWidget(self.title, 1, QtCore.Qt.AlignmentFlag.AlignCenter)
        row.addSpacing(14)  # balances the close button so the title stays centred

    def enterEvent(self, event) -> None:
        self.close_button.reveal = True
        self.close_button.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.close_button.reveal = False
        self.close_button.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._grab = event.globalPosition().toPoint() - self._pane.pos()
            self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
            self._pane.raise_()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._grab is not None:
            self._pane.move_within(event.globalPosition().toPoint() - self._grab)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        self._grab = None
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)


class FloatingPane(QtWidgets.QFrame):
    """Float ``body`` over the window's content. Closing hides it; the body survives."""

    visibility_changed = QtCore.Signal(bool)

    def __init__(self, host: QtWidgets.QWidget, title: str, body: QtWidgets.QWidget, *,
                 minimum: tuple[int, int] = (300, 320)) -> None:
        super().__init__(host)
        self.setObjectName("floatingPane")
        self.setAccessibleName(title)
        self.setMouseTracking(True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.ClickFocus)
        self._minimum = QtCore.QSize(minimum[0] + 2 * _SHADOW, minimum[1] + 2 * _SHADOW)
        self._edges = QtCore.Qt.Edge(0)
        self._start: tuple[QtCore.QPoint, QtCore.QRect] | None = None
        self._placed = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(_SHADOW + 1, _SHADOW + 1, _SHADOW + 1, _SHADOW + 1)
        layout.setSpacing(0)
        self.header = _Header(self, title)
        self.header.setMouseTracking(True)
        layout.addWidget(self.header)
        self.body = body
        layout.addWidget(body, 1)
        host.installEventFilter(self)
        self.hide()

    # Placement ---------------------------------------------------------------
    @property
    def placed(self) -> bool:
        return self._placed

    def place(self, rect: QtCore.QRect) -> None:
        """Set the pane's size and position, adjusted to stay inside the window."""
        self._placed = True
        self.setGeometry(rect)
        self.keep_inside()

    def forget_place(self) -> None:
        self.close_pane()
        self._placed = False

    def keep_inside(self) -> None:
        host = self.parentWidget().size()
        width = min(max(self.width(), self._minimum.width()), max(120, host.width()))
        height = min(max(self.height(), self._minimum.height()), max(120, host.height()))
        if (width, height) != (self.width(), self.height()):
            self.resize(width, height)
        self.move_within(self.pos())

    def move_within(self, position: QtCore.QPoint) -> None:
        host = self.parentWidget().size()
        x = max(_VISIBLE - self.width(), min(position.x(), host.width() - _VISIBLE))
        y = max(-_SHADOW, min(position.y(), host.height() - _HEADER - _SHADOW))
        self.move(x, y)

    def show_pane(self) -> None:
        self.keep_inside()
        self.show()
        self.raise_()
        self.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

    def close_pane(self) -> None:
        self.hide()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        # Hiding the whole window is not the operator closing the pane.
        if self.isHidden():
            self.visibility_changed.emit(False)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.parentWidget() and event.type() == QtCore.QEvent.Type.Resize and self._placed:
            self.keep_inside()
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.close_pane()
            return
        super().keyPressEvent(event)

    # Resizing from any edge --------------------------------------------------
    def _edges_at(self, point: QtCore.QPoint) -> QtCore.Qt.Edge:
        grip = _SHADOW + 3
        edges = QtCore.Qt.Edge(0)
        if point.x() <= grip:
            edges |= QtCore.Qt.Edge.LeftEdge
        elif point.x() >= self.width() - grip:
            edges |= QtCore.Qt.Edge.RightEdge
        if point.y() <= grip:
            edges |= QtCore.Qt.Edge.TopEdge
        elif point.y() >= self.height() - grip:
            edges |= QtCore.Qt.Edge.BottomEdge
        return edges

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        self.raise_()
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._edges = self._edges_at(event.position().toPoint())
            if self._edges:
                self._start = (event.globalPosition().toPoint(), self.geometry())
        event.accept()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        Edge = QtCore.Qt.Edge
        if self._start is None:
            edges = self._edges_at(event.position().toPoint())
            shapes = QtCore.Qt.CursorShape
            if edges in (Edge.LeftEdge | Edge.TopEdge, Edge.RightEdge | Edge.BottomEdge):
                self.setCursor(shapes.SizeFDiagCursor)
            elif edges in (Edge.RightEdge | Edge.TopEdge, Edge.LeftEdge | Edge.BottomEdge):
                self.setCursor(shapes.SizeBDiagCursor)
            elif edges & (Edge.LeftEdge | Edge.RightEdge):
                self.setCursor(shapes.SizeHorCursor)
            elif edges:
                self.setCursor(shapes.SizeVerCursor)
            else:
                self.unsetCursor()
            return
        origin, start = self._start
        delta = event.globalPosition().toPoint() - origin
        rect = QtCore.QRect(start)
        if self._edges & Edge.LeftEdge:
            rect.setLeft(min(start.left() + delta.x(), start.right() - self._minimum.width() + 1))
        if self._edges & Edge.RightEdge:
            rect.setRight(max(start.right() + delta.x(), start.left() + self._minimum.width() - 1))
        if self._edges & Edge.TopEdge:
            rect.setTop(max(-_SHADOW, min(start.top() + delta.y(), start.bottom() - self._minimum.height() + 1)))
        if self._edges & Edge.BottomEdge:
            rect.setBottom(max(start.bottom() + delta.y(), start.top() + self._minimum.height() - 1))
        self.setGeometry(rect)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._start is not None:
            self._start = None
            self.keep_inside()

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        frame = QtCore.QRectF(self.rect()).adjusted(_SHADOW, _SHADOW, -_SHADOW, -_SHADOW)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        # Stacked translucent outlines: no graphics effect, so live views inside never rasterize twice.
        for spread in range(_SHADOW, 0, -1):
            painter.setBrush(QtGui.QColor(48, 22, 30, 9))
            painter.drawRoundedRect(frame.adjusted(-spread, -spread + 2, spread, min(spread + 2, _SHADOW)),
                                    12 + spread, 12 + spread)
        painter.setPen(QtGui.QPen(QtGui.QColor(76, 0, 16, 60), 1))
        painter.setBrush(QtGui.QColor("#FBF8F6"))
        painter.drawRoundedRect(frame.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        line = frame.top() + _HEADER + 0.5
        painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0, 24), 1))
        painter.drawLine(QtCore.QPointF(frame.left() + 1, line), QtCore.QPointF(frame.right() - 1, line))
