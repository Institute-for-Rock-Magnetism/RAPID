"""The live half of the Measurement page: VB6's measurement window, redrawn.

It follows the SQUID readings one by one, for the holder and for each specimen, beside the
instrument twin. Everything here only displays.
"""
from __future__ import annotations

import math

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.live_block import LABELS, ROLES, LiveBlock, direction, quality

AXIS_COLORS = ('#C62828', '#2E7D32', '#1565C0')
INK, MUTED, MAROON, GOLD = '#2b2326', '#6b5a5e', '#7A0219', '#C98A00'
_QUALITY = {'good': ('#DDF3E4', '#14532D'), 'fair': ('#FFF3D1', '#5B3A00'), 'poor': ('#FEE2E2', '#7F1D1D'),
            '': ('rgba(255,253,250,0.72)', INK)}
Align = QtCore.Qt.AlignmentFlag


def section(text: str) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setObjectName('sectionHdr')
    return label


def sci(value: float | None, digits: int = 3) -> str:
    return '—' if value is None or not math.isfinite(value) else f'{value:.{digits}e}'


def _text(size: int = 12, color: str = INK, weight: int = 400) -> str:
    return f'font-size: {size}px; color: {color}; font-weight: {weight}; background: transparent;'


class NoteLabel(QtWidgets.QLabel):
    """Wrapped text that takes only the height it needs.

    An ordinary wrapped label makes the whole page lay out by its preferred height, so the page
    would grow past the window and scroll while the text is shown.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWordWrap(True)

    def hasHeightForWidth(self) -> bool:
        return False

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(super().sizeHint().width(), self.minimumHeight())

    def _fit(self) -> None:
        self.setMinimumHeight(max(0, super().heightForWidth(self.width())))
        self.updateGeometry()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()


class Tile(QtWidgets.QFrame):
    """A caption over one value. ``value`` is an ordinary label, so callers just set its text."""

    def __init__(self, caption: str, tip: str = '', *, size: int = 17) -> None:
        super().__init__()
        self.setObjectName('liveTile')
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(10, 5, 10, 6)
        column.setSpacing(0)
        title = QtWidgets.QLabel(caption)
        title.setStyleSheet(_text(11, MUTED, 600))
        self.value = QtWidgets.QLabel('—')
        self.value.setAccessibleName(caption)
        self.value.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.value.setStyleSheet(_text(size, INK, 700))
        column.addWidget(title)
        column.addWidget(self.value)
        self.setToolTip(tip)
        self.set_quality('')

    def set_quality(self, level: str) -> None:
        back, _ink = _QUALITY[level]
        self.setProperty('quality', level)
        self.setStyleSheet(f'QFrame#liveTile {{ background: {back}; border: 1px solid rgba(122,2,25,0.14);'
                           ' border-radius: 9px; }')


class BlockTable(QtWidgets.QWidget):
    """Both zeros, then the four positions, as on VB6's window. The row being read now is marked."""

    COLUMNS = ('X', 'Y', 'Z', 'Dec', 'Inc')

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName('Readings in this block')
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)
        for column, title in enumerate(self.COLUMNS, start=1):
            label = QtWidgets.QLabel(title)
            label.setAlignment(Align.AlignCenter)
            label.setStyleSheet(_text(12, AXIS_COLORS[column - 1] if column < 4 else MUTED, 700))
            grid.addWidget(label, 0, column)
            grid.setColumnStretch(column, 3 if column < 4 else 2)
        self.names, self.cells = [], []
        for title, row in zip(LABELS, (1, 3, 4, 5, 6, 2)):  # readings come in as zero, positions, zero
            name = QtWidgets.QLabel(title)
            name.setMinimumWidth(44)
            grid.addWidget(name, row, 0)
            self.names.append(name)
            cells = []
            for column in range(1, 6):
                cell = QtWidgets.QLabel('')
                cell.setAlignment(Align.AlignCenter)
                cell.setMinimumHeight(24)
                grid.addWidget(cell, row, column)
                cells.append(cell)
            self.cells.append(cells)
        name = QtWidgets.QLabel('Mean')
        name.setStyleSheet(_text(12, INK, 700))
        grid.addWidget(name, 7, 0)
        self.mean = []  # the page fills these in
        for column in (1, 2, 3):
            cell = QtWidgets.QLabel('—')
            cell.setAlignment(Align.AlignCenter)
            cell.setMinimumHeight(24)
            cell.setToolTip('Mean of the four positions, in emu')
            cell.setStyleSheet(_text(12, INK, 700))
            grid.addWidget(cell, 7, column)
            self.mean.append(cell)
        self._active = None
        self._style_rows(-1)

    def _style_rows(self, active: int) -> None:
        if active == self._active:
            return
        self._active = active
        for row, (name, cells) in enumerate(zip(self.names, self.cells)):
            now = row == active
            name.setStyleSheet(_text(12, MAROON if now else MUTED, 700 if now else 600))
            back = 'rgba(253,181,21,0.30)' if now else 'rgba(122,2,25,0.05)' if row in (0, 5) else 'rgba(255,255,255,0.75)'
            for cell in cells:
                cell.setStyleSheet(f'font-size: 12px; color: {INK}; background: {back}; border-radius: 5px;')

    def show_block(self, block: LiveBlock | None, measuring: bool) -> None:
        for row, role in enumerate(ROLES):
            values = None
            if block is not None:
                values = block.emu(role) if row in (0, 5) else block.corrected(row - 1)
            texts = [''] * 5
            if values is not None:
                texts[:3] = [sci(value) for value in values]
                if row not in (0, 5):
                    texts[3:] = [f'{value:.1f}' for value in direction(values)]
            for cell, text in zip(self.cells[row], texts):
                cell.setText(text)
        following = block.next_role if block is not None and measuring else ''
        self._style_rows(ROLES.index(following) if following else -1)


class StepPlot(QtWidgets.QWidget):
    """A painted plot whose steps can be pointed at. ``pointed`` gives the step's place, or -1."""

    pointed = QtCore.Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.setMouseTracking(True)
        self.texts: list[str] = []
        self.lit = -1
        self._marks: list[tuple[QtCore.QPointF, int]] = []  # where the last paint put each step

    def light(self, step: int) -> None:
        """Ring one step, whichever plot it was pointed at on."""
        if step != self.lit:
            self.lit = step
            self.update()

    def step_at(self, where: QtCore.QPointF) -> int:
        near = min(self._marks, key=lambda mark: QtCore.QLineF(mark[0], where).length(), default=None)
        return near[1] if near is not None and QtCore.QLineF(near[0], where).length() <= 11 else -1

    def _ring(self, painter: QtGui.QPainter) -> None:
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.setPen(QtGui.QPen(QtGui.QColor(GOLD), 2.4))
        for where, step in self._marks:
            if step == self.lit:
                painter.drawEllipse(where, 8, 8)

    def mouseMoveEvent(self, event) -> None:
        step = self.step_at(event.position())
        self.pointed.emit(step)
        text = self.texts[step] if 0 <= step < len(self.texts) else ''
        QtWidgets.QToolTip.showText(event.globalPosition().toPoint(), text, self)

    def leaveEvent(self, event) -> None:
        self.pointed.emit(-1)
        super().leaveEvent(event)


class Stereonet(StepPlot):
    """Equal-area net. Filled points are in the lower hemisphere, open ones in the upper."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(190, 190)
        self.setAccessibleName('Equal-area plot of directions')
        self.path: list[tuple[float, float]] = []
        self.positions: list[tuple[float, float]] = []
        self.current: tuple[float, float] | None = None
        self.spread: float | None = None

    def set_directions(self, *, path=None, positions=None, current=None, spread=None) -> None:
        if path is not None:
            self.path = list(path)
        self.positions, self.current, self.spread = list(positions or ()), current, spread
        self.setAccessibleDescription('No direction yet' if current is None
                                      else f'Declination {current[0]:.1f}, inclination {current[1]:.1f} degrees')
        self.update()

    @staticmethod
    def project(dec: float, inc: float) -> tuple[float, float]:
        radius = math.sqrt(max(0., 1 - math.sin(math.radians(abs(inc)))))
        return radius * math.sin(math.radians(dec)), -radius * math.cos(math.radians(dec))

    @staticmethod
    def circle(dec: float, inc: float, angle: float):
        """Points ``angle`` degrees from a direction, as (dec, inc)."""
        d, i, a = map(math.radians, (dec, inc, angle))
        axis = (math.cos(i) * math.cos(d), math.cos(i) * math.sin(d), math.sin(i))
        u = (-math.sin(i) * math.cos(d), -math.sin(i) * math.sin(d), math.cos(i))
        v = (-math.sin(d), math.cos(d), 0.)
        for step in range(73):
            turn = math.radians(5 * step)
            n, e, z = (math.cos(a) * p + math.sin(a) * (math.cos(turn) * q + math.sin(turn) * r)
                       for p, q, r in zip(axis, u, v))
            yield math.degrees(math.atan2(e, n)), math.degrees(math.asin(max(-1., min(1., z))))

    def paintEvent(self, _event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        radius = min(self.width(), self.height()) / 2 - 18
        center = QtCore.QPointF(self.width() / 2, self.height() / 2)
        painter.setPen(QtGui.QPen(QtGui.QColor(INK), 1.4))
        painter.setBrush(QtGui.QColor('#fffdf8'))
        painter.drawEllipse(center, radius, radius)
        painter.setPen(QtGui.QPen(QtGui.QColor(43, 35, 38, 40), 1))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        for inc in (30, 60):
            size = radius * math.sqrt(1 - math.sin(math.radians(inc)))
            painter.drawEllipse(center, size, size)
        for turn in range(0, 180, 30):
            dx, dy = radius * math.sin(math.radians(turn)), radius * math.cos(math.radians(turn))
            painter.drawLine(center + QtCore.QPointF(dx, dy), center - QtCore.QPointF(dx, dy))
        painter.setPen(QtGui.QColor(MUTED))
        for text, dx, dy in (('0', 0, -1), ('90', 1, 0), ('180', 0, 1), ('270', -1, 0)):
            at = center + QtCore.QPointF(dx * (radius + 10), dy * (radius + 9))
            painter.drawText(QtCore.QRectF(at.x() - 16, at.y() - 8, 32, 16), Align.AlignCenter, text)

        def at(dec, inc):
            x, y = self.project(dec, inc)
            return center + QtCore.QPointF(x * radius, y * radius)

        def dot(where, color, size):
            painter.setPen(QtGui.QPen(QtGui.QColor(color), 1.6))
            painter.setBrush(QtGui.QColor(color) if where[1] >= 0 else QtGui.QColor('#fffdf8'))
            painter.drawEllipse(at(*where), size, size)

        self._marks = [(at(*where), step) for step, where in enumerate(self.path)]
        if self.current is not None and len(self.path) < len(self.texts):
            self._marks.append((at(*self.current), len(self.path)))
        line = [at(*where) for where in self.path] + ([at(*self.current)] if self.current is not None else [])
        painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 110), 1.2))
        painter.drawPolyline(line)
        for where in self.path:
            dot(where, '#B4606F', 3.5)
        for where in self.positions:
            dot(where, '#1565C0', 3.5)
        if self.current is not None:
            if self.spread is not None and 0 < self.spread < 80:
                painter.setPen(QtGui.QPen(QtGui.QColor(GOLD), 1.6))
                previous = None
                for dec, inc in self.circle(*self.current, self.spread):
                    point = at(dec, inc)
                    # The circle can cross into the other hemisphere, where it starts again at the rim.
                    if previous is not None and QtCore.QLineF(previous, point).length() < radius / 2:
                        painter.drawLine(previous, point)
                    previous = point
            dot(self.current, MAROON, 6)
        self._ring(painter)


class Zijderveld(StepPlot):
    """Orthographic plot of this sample's steps: filled north-east, open north-down."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(190, 170)
        self.setAccessibleName('Zijderveld plot of the finished steps')
        self.vectors: list[tuple[float, float, float]] = []
        self.saved = 0

    def set_vectors(self, vectors, saved: int = 0) -> None:
        """``saved`` of the first vectors come from the sample's file, and are drawn smaller."""
        self.vectors, self.saved = list(vectors), saved
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        area = QtCore.QRectF(self.rect()).adjusted(16, 18, -16, -18)
        painter.setPen(QtGui.QColor(MUTED))
        self._marks = []
        if not self.vectors:
            painter.drawText(area, Align.AlignCenter, 'Shows each step once it is measured')
            return
        points = [((n, e), (n, d)) for n, e, d in self.vectors]
        xs = [0., *(n for (n, _), _ in points)]
        ys = [0., *(value for flat, up in points for value in (flat[1], up[1]))]
        span = max(max(xs) - min(xs), max(ys) - min(ys)) or 1.
        scale = min(area.width(), area.height()) / (1.15 * span)
        middle = area.center()
        shift = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2

        def at(x, y):
            return QtCore.QPointF(middle.x() + (x - shift[0]) * scale, middle.y() + (y - shift[1]) * scale)

        origin = at(0, 0)
        painter.setPen(QtGui.QPen(QtGui.QColor(43, 35, 38, 120), 1))
        painter.drawLine(QtCore.QPointF(area.left(), origin.y()), QtCore.QPointF(area.right(), origin.y()))
        painter.drawLine(QtCore.QPointF(origin.x(), area.top()), QtCore.QPointF(origin.x(), area.bottom()))
        painter.setPen(QtGui.QColor(MUTED))
        painter.drawText(QtCore.QRectF(area.right() - 30, origin.y() - 17, 44, 16), Align.AlignCenter, 'N')
        painter.drawText(QtCore.QRectF(origin.x() - 50, area.bottom() + 1, 100, 16), Align.AlignCenter, 'E, Down')
        for which, color, filled in ((0, MAROON, True), (1, '#1565C0', False)):
            path = [at(*pair[which]) for pair in points]
            painter.setPen(QtGui.QPen(QtGui.QColor(color), 1.6))
            painter.drawPolyline(path)
            painter.setBrush(QtGui.QColor(color) if filled else QtGui.QColor('#fffdf8'))
            for index, point in enumerate(path):
                size = 2.6 if index < self.saved else 4.2
                painter.drawEllipse(point, size, size)
                self._marks.append((point, index))
        self._ring(painter)


class PositionPlot(QtWidgets.QWidget):
    """X, Y and Z at the four positions, baseline removed and turned back. Flat lines agree."""

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(76)
        self.setAccessibleName('Moment on each axis at the four positions')
        self.setToolTip('Each axis at 0°, 90°, 180° and 270°, turned back to 0°. A good measurement gives flat lines.')
        self.rows: list[tuple[int, tuple[float, float, float]]] = []

    def set_block(self, block: LiveBlock | None) -> None:
        self.rows = [] if block is None else [(index, vector) for index in range(4)
                                              if (vector := block.corrected(index)) is not None]
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        frame = QtCore.QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 36), 1))
        painter.setBrush(QtGui.QColor('#fffdf8'))
        painter.drawRoundedRect(frame, 9, 9)
        area = frame.adjusted(66, 12, -26, -22)
        peak = max((abs(value) for _, vector in self.rows for value in vector), default=0.) or 1.
        middle, half = area.center().y(), area.height() / 2
        across = [area.left() + area.width() * index / 3 for index in range(4)]
        painter.setPen(QtGui.QPen(QtGui.QColor(43, 35, 38, 36), 1))
        for x in across:
            painter.drawLine(QtCore.QPointF(x, area.top()), QtCore.QPointF(x, area.bottom()))
        painter.setPen(QtGui.QPen(QtGui.QColor(43, 35, 38, 110), 1))
        painter.drawLine(QtCore.QPointF(area.left(), middle), QtCore.QPointF(area.right(), middle))
        painter.setPen(QtGui.QColor(MUTED))
        for x, text in zip(across, LABELS[1:5]):
            painter.drawText(QtCore.QRectF(x - 24, area.bottom() + 3, 48, 16), Align.AlignCenter, text)
        ticks = [(0., '0')] + ([(1., f'{peak:.1e}'), (-1., f'{-peak:.1e}')] if self.rows else [])
        for level, text in ticks:
            painter.drawText(QtCore.QRectF(frame.left() + 2, middle - level * half - 8, 58, 16),
                             Align.AlignRight | Align.AlignVCenter, text)
        for axis, color in enumerate(AXIS_COLORS):
            path = [QtCore.QPointF(across[index], middle - vector[axis] / peak * half) for index, vector in self.rows]
            painter.setPen(QtGui.QPen(QtGui.QColor(color), 2))
            painter.drawPolyline(path)
            painter.setBrush(QtGui.QColor(color))
            for point in path:
                painter.drawEllipse(point, 3.2, 3.2)
        if self.rows:
            # Keep close letters apart, in the order of their lines.
            index, vector = self.rows[-1]
            order = sorted(range(3), key=lambda axis: -vector[axis])
            ys = [middle - vector[axis] / peak * half for axis in order]
            for place in (1, 2):
                ys[place] = max(ys[place], ys[place - 1] + 13)
            extra = max(0., ys[-1] - area.bottom())
            for axis, y in zip(order, ys):
                painter.setPen(QtGui.QColor(AXIS_COLORS[axis]))
                painter.drawText(QtCore.QRectF(across[index] + 7, y - extra - 8, 14, 16), Align.AlignCenter, 'XYZ'[axis])


class ChangeTable(QtWidgets.QWidget):
    """How far the moment and direction moved since the last step and since the first."""

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName('Change since earlier steps')
        grid = QtWidgets.QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        for column, (title, tip) in enumerate((
                ('Moment', 'Change in moment, as a percentage of the earlier step'),
                ('Direction', 'Angle between the two directions'),
                ('Path', 'Every step-to-step change in direction since then, added up')), start=1):
            label = QtWidgets.QLabel(title)
            label.setAlignment(Align.AlignCenter)
            label.setStyleSheet(_text(11, MUTED, 600))
            label.setToolTip(tip)
            grid.addWidget(label, 0, column)
            grid.setColumnStretch(column, 1)
        grid.setColumnStretch(0, 1)
        self.names, self.cells = [], []
        for row in (1, 2):
            name = QtWidgets.QLabel()
            name.setStyleSheet(_text(12, MUTED, 600))
            grid.addWidget(name, row, 0)
            self.names.append(name)
            cells = []
            for column in (1, 2, 3):
                cell = QtWidgets.QLabel()
                cell.setAlignment(Align.AlignCenter)
                cell.setStyleSheet(_text(13, INK, 700))
                grid.addWidget(cell, row, column)
                cells.append(cell)
            self.cells.append(cells)
        self.show_changes(None)

    def show_changes(self, changes, saved: int = 0) -> None:
        self.setToolTip(f"{saved} earlier step{'s' if saved != 1 else ''} read from the sample's file" if saved
                        else "No earlier steps in the sample's file")
        for name, cells, title, change in zip(self.names, self.cells, ('last step', 'first step'), changes or (None, None)):
            name.setText(f'Since {title}' + (f', {change.label}' if change else ''))
            texts = ('—',) * 3 if change is None else (
                '—' if change.moment_percent is None else f'{change.moment_percent:+.1f} %',
                f'{change.angle_deg:.1f}°', f'{change.path_deg:.1f}°')
            for cell, text in zip(cells, texts):
                cell.setText(text)


class ResultsTable(QtWidgets.QTableWidget):
    """Every finished step of the run, newest at the bottom."""

    HEADERS = ('Sample', 'Step', 'Moment, emu', 'Dec', 'Inc', 'CSD')

    def __init__(self) -> None:
        super().__init__(0, len(self.HEADERS))
        self.setAccessibleName('Results in this run')
        self.setHorizontalHeaderLabels(self.HEADERS)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(24)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self.setStyleSheet('font-size: 12px;')
        header = self.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)

    def add(self, *values: str) -> None:
        row = self.rowCount()
        self.insertRow(row)
        for column, text in enumerate(values):
            item = QtWidgets.QTableWidgetItem(text)
            if column > 1:
                item.setTextAlignment(Align.AlignCenter)
            self.setItem(row, column, item)
        self.scrollToBottom()

    def mark_csd(self, reason: str) -> None:
        """Color the newest row's CSD as over the limit."""
        item = self.item(self.rowCount() - 1, self.HEADERS.index('CSD'))
        back, ink = _QUALITY['poor']
        item.setBackground(QtGui.QColor(back))
        item.setForeground(QtGui.QColor(ink))
        item.setToolTip(reason)


class HolderCard(QtWidgets.QFrame):
    """The empty-rod measurement that is subtracted from the specimens."""

    def __init__(self) -> None:
        super().__init__()
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.moment = Tile('Moment', size=14)
        self.age = Tile('Age', size=14)
        self.identity = Tile('Record', size=14)
        self.identity.value.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        row.addWidget(self.moment, 3)
        row.addWidget(self.age, 2)
        row.addWidget(self.identity, 3)
        column.addLayout(row)
        self.axes = QtWidgets.QLabel('Not measured in this run yet')
        self.axes.setAccessibleName('Holder moment on each axis')
        self.axes.setStyleSheet(_text(12, MUTED))
        column.addWidget(self.axes)
        self.summary = QtWidgets.QLabel()
        self.summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet(_text(12, MUTED))
        self.summary.setParent(self)
        self.summary.hide()  # the full statistics are long, so they are the card's tooltip

    def set_summary(self, text: str) -> None:
        self.summary.setText(text)
        self.setToolTip(text)

    def show_axes(self, mean) -> None:
        self.axes.setText('X {}   Y {}   Z {} emu'.format(*(sci(value) for value in mean)))


def holder_message(fit, retries: int = 0) -> tuple[str, str]:
    """What was decided about the holder, and the background the samples will use."""
    retry = '' if not retries else (' First try repeated: the SQUID baseline jumped.' if retries == 1
                                    else f' Repeated {retries} times: the SQUID baseline jumped.')
    if fit is None or fit.holder_model == 'vb6_raw':
        return 'Holder accepted and subtracted.', "Each position has the holder's reading there removed, as in VB6." + retry
    size, drift = f'{fit.magnitude_emu:.1e} emu', fit.drift_factor * fit.drift_scale
    scatter = fit.sigma_factor * fit.uncertainty
    if fit.decision == 'subtracted':
        return ('Holder accepted and subtracted.',
                f'{size} is above drift and scatter ({max(drift, scatter):.1e}). '
                'Samples: average of their two zeros and the holder removed.' + retry)
    limit = f'the drift ({drift:.1e})' if fit.magnitude_emu <= drift else f'its scatter ({scatter:.1e})'
    return ('Holder accepted, too weak to subtract.',
            f'{size} is within {limit}. Samples: only the average of their two zeros removed.' + retry)


class HolderNotice(QtWidgets.QFrame):
    """Says once, after the holder is accepted, which background the samples use. It never pauses the run."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('holderNotice')
        self.setAccessibleName('Holder result')
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Fixed)
        self.setStyleSheet('QFrame#holderNotice { background: #DDF3E4; border: 1px solid #7FB994; border-radius: 9px; }')
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(12, 3, 6, 3)
        self.text = NoteLabel()
        self.text.setStyleSheet(_text(13, INK))
        row.addWidget(self.text, 1)
        close = QtWidgets.QToolButton()
        close.setText('✕')
        close.setToolTip('Hide this message')
        close.setAccessibleName('Hide the holder message')
        close.setAutoRaise(True)
        close.clicked.connect(self.hide)
        row.addWidget(close, 0, Align.AlignTop)
        self.hide()

    def show_result(self, fit, retries: int = 0) -> None:
        self.show_message(*holder_message(fit, retries))

    def show_message(self, title: str, detail: str) -> None:
        self.text.setText(f'<b style="color:#14532D">{title}</b> {detail}')
        self.setAccessibleDescription(f'{title} {detail}')
        self.show()


class LiveMeasurement(QtCore.QObject):
    """Collect the monitor's readings into the current block and pass it to the page."""

    block_changed = QtCore.Signal(object, bool)  # LiveBlock, still measuring

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._monitor = None
        self._context = lambda: {}
        self._serial = 0
        self.block: LiveBlock | None = None
        self.count = 0
        self._name = None
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self.poll)

    def attach(self, monitor, context) -> None:
        self._monitor, self._context = monitor, context
        self._serial = max((reading.serial for reading in monitor.readings_since(0)), default=0)
        self._timer.start()

    def poll(self) -> None:
        if self._monitor is None:
            return
        for reading in self._monitor.readings_since(self._serial):
            self._serial = reading.serial
            if reading.role not in ROLES:
                continue
            if reading.role == ROLES[0] or self.block is None or self.block.complete:
                context = self._context()
                name = context.get('name', '')
                self.count = self.count + 1 if name == self._name else 1
                self._name = name
                self.block = LiveBlock(name, bool(context.get('holder')), bool(context.get('up', True)))
            self.block.add(reading)
            self.block_changed.emit(self.block, not self.block.complete)
