"""Compact session browser for the Live workspace."""
from __future__ import annotations

from datetime import date, timedelta

from PySide6 import QtCore, QtGui, QtWidgets

from .designs.umn_soft import get_palette
from .history import VrmSessionSummary
from .history_view import _format_duration, _format_local_start, _status_badge_spec

_ROLE = QtCore.Qt.ItemDataRole.UserRole


class _SessionDelegate(QtWidgets.QStyledItemDelegate):
    """Paint only visible rows, without creating a widget tree per session."""

    def paint(self, painter, option, index):
        palette = self.parent().colors
        summary = index.data(_ROLE)
        rect = option.rect
        painter.save()
        painter.setClipRect(rect)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        font = option.font
        font.setBold(True)
        painter.setFont(font)
        center = QtCore.Qt.AlignmentFlag.AlignVCenter
        if summary is None:
            painter.fillRect(rect, QtGui.QColor(palette.section_bg))
            painter.setPen(QtGui.QColor(palette.maroon))
            painter.drawText(rect.adjusted(6, 0, -4, 0), center, index.data())
            painter.restore()
            return

        state = QtWidgets.QStyle.StateFlag
        if option.state & (state.State_Selected | state.State_MouseOver):
            painter.fillRect(rect, QtGui.QColor(palette.maroon_soft_bg))
        painter.setPen(QtGui.QColor(palette.card_border))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        upper = rect.adjusted(6, 3, -6, -rect.height() // 2)
        lower = rect.adjusted(6, rect.height() // 2, -6, -3)
        time = _format_local_start(summary)[0].split()[-1]
        painter.setPen(QtGui.QColor(palette.maroon))
        painter.drawText(upper, center, time)
        upper.setLeft(upper.left() + painter.fontMetrics().horizontalAdvance("00:00") + 9)
        painter.setPen(QtGui.QColor(palette.text_primary))
        name = painter.fontMetrics().elidedText(summary.path.name, QtCore.Qt.ElideMiddle, upper.width())
        painter.drawText(upper, center, name)

        text, style = _status_badge_spec(summary)
        tone = style.removeprefix("statusBadge").lower()
        if summary.status in ("operator_stopped", "window_closed", "complete"):
            text, tone = "Complete", "ok"
        font.setPixelSize(12)
        painter.setFont(font)
        badge = QtCore.QRect(lower)
        badge.setWidth(min(lower.width() // 2, painter.fontMetrics().horizontalAdvance(text) + 14))
        badge.moveRight(lower.right())
        painter.setBrush(QtGui.QColor(getattr(palette, f"badge_{tone}_bg")))
        painter.setPen(QtGui.QColor(getattr(palette, f"badge_{tone}_border")))
        painter.drawRoundedRect(badge, 7, 7)
        painter.setPen(QtGui.QColor(getattr(palette, f"badge_{tone}_text")))
        painter.drawText(badge, QtCore.Qt.AlignCenter, text)
        lower.setRight(badge.left() - 4)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QtGui.QColor(palette.text_secondary))
        rows = "—" if summary.row_count is None else f"{summary.row_count:,}"
        info = f"{_format_duration(summary)}  ·  {rows} {'row' if summary.row_count == 1 else 'rows'}"
        painter.drawText(lower, center, info)
        painter.restore()


class SidebarRail(QtWidgets.QAbstractButton):
    """Slim strip on the window edge that reopens a collapsed session sidebar."""

    WIDTH = 30

    def __init__(self, sidebar: "HistorySidebar"):
        super().__init__()
        self._sidebar = sidebar
        self.setObjectName("sidebarRail")
        self.setFixedWidth(self.WIDTH)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setToolTip("Show session history (Ctrl+B)")
        self.setAccessibleName("Show session history")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_Hover)

    def sizeHint(self) -> QtCore.QSize:  # noqa: N802
        return QtCore.QSize(self.WIDTH, 140)

    def paintEvent(self, _event) -> None:  # noqa: N802
        colors = self._sidebar.colors
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        active = self.underMouse() or self.hasFocus() or self.isDown()
        painter.setBrush(QtGui.QColor(colors.maroon_soft_bg if active else colors.section_bg))
        border = QtGui.QColor(colors.maroon if self.hasFocus() else colors.card_border)
        painter.setPen(QtGui.QPen(border, 2 if self.hasFocus() else 1))
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QtGui.QColor(colors.maroon))
        painter.drawText(QtCore.QRect(0, 8, self.width(), 18), QtCore.Qt.AlignmentFlag.AlignCenter, "›")
        painter.translate(self.width() / 2, 34)
        painter.rotate(90)
        metrics = painter.fontMetrics()
        painter.drawText(0, metrics.ascent() // 2 - metrics.descent() // 2, "Sessions")
        painter.end()


class HistorySidebar(QtWidgets.QFrame):
    session_requested = QtCore.Signal(object)
    collapse_requested = QtCore.Signal()
    DEFAULT_WIDTH = 280

    def __init__(self, theme: str):
        super().__init__()
        self.setObjectName("historySidebar")
        self.setMinimumWidth(242)
        self.setMaximumWidth(480)
        self.preferred_width = self.DEFAULT_WIDTH
        self.rail: SidebarRail | None = None
        self.colors = get_palette(theme)
        self._sessions: list[VrmSessionSummary] = []
        self._scanning = False
        self._day = date.today()
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        header = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("Session history")
        title.setObjectName("plotTitle")
        header.addWidget(title, 1)
        self.refresh_btn = QtWidgets.QPushButton("Refresh")
        self.refresh_btn.setToolTip("Rescan current and recent CSV folders")
        header.addWidget(self.refresh_btn)
        self.collapse_btn = QtWidgets.QPushButton("‹")
        self.collapse_btn.setObjectName("sidebarCollapse")
        self.collapse_btn.setFixedWidth(30)
        self.collapse_btn.setToolTip("Hide session history (Ctrl+B)")
        self.collapse_btn.setAccessibleName("Hide session history")
        self.collapse_btn.clicked.connect(self.collapse_requested)
        header.addWidget(self.collapse_btn)
        layout.addLayout(header)
        self.filter_edit = QtWidgets.QLineEdit()
        self.filter_edit.setPlaceholderText("Filter by file name or date")
        self.filter_edit.setAccessibleName("Filter session history by file name or date")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._rebuild)
        layout.addWidget(self.filter_edit)
        self.list = QtWidgets.QListWidget()
        self.list.setObjectName("sessionList")
        self.list.setAccessibleName("Session history")
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setItemDelegate(_SessionDelegate(self))
        self.list.itemClicked.connect(self._open)
        self.list.itemActivated.connect(self._open)
        self.list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        layout.addWidget(self.list, 1)
        self.count = QtWidgets.QLabel()
        self.count.setObjectName("subtitle")
        layout.addWidget(self.count)
        # Long runs can cross midnight without a refresh or a folder change.
        self._clock = QtCore.QTimer(self, interval=60_000)
        self._clock.timeout.connect(self._check_day)
        self._clock.start()

    def _check_day(self):
        if date.today() != self._day:
            self._rebuild()

    def _apply_embedded_theme(self, theme):
        self.colors = get_palette(theme)
        self.list.viewport().update()
        if self.rail is not None:
            self.rail.update()

    def scan_started(self):
        self._scanning = True
        self.count.setText("Scanning folders…")

    def set_sessions(self, sessions):
        self._scanning = False
        self._sessions = sessions
        self._rebuild()

    def _rebuild(self):
        self.list.clear()
        self._day = date.today()
        headings = {str(self._day): "Today", str(self._day - timedelta(days=1)): "Yesterday"}
        query = self.filter_edit.text().strip().casefold()
        previous = None
        count = 0
        line = self.list.fontMetrics().height()
        for summary in self._sessions:
            start, tip = _format_local_start(summary)
            day = start.split()[0]
            heading = headings.get(day, day)
            if query not in f"{summary.path.name} {day} {heading}".casefold():
                continue
            if heading != previous:
                group = QtWidgets.QListWidgetItem(heading, self.list)
                group.setFlags(QtCore.Qt.ItemIsEnabled)
                group.setSizeHint(QtCore.QSize(0, line + 10))
                previous = heading
            item = QtWidgets.QListWidgetItem(self.list)
            item.setSizeHint(QtCore.QSize(0, 2 * line + 16))
            item.setToolTip(f"{summary.path}\n{tip}\n{summary.reason or summary.status}")
            self._update_item(item, summary)
            count += 1
        if not self._scanning:
            text = "1 session" if count == 1 else f"{count} sessions"
            self.count.setText(f"{count} of {len(self._sessions)} sessions" if query else text)

    def _update_item(self, item, summary):
        item.setData(_ROLE, summary)
        item.setText(f"{summary.path.name} {_format_local_start(summary)[0]} "
                     f"{_format_duration(summary)} {summary.row_count} rows {_status_badge_spec(summary)[0]}")

    def update_recording(self, summary):
        item = self.list.item(1)
        current = item.data(_ROLE) if item else None
        if current is not None and current.status == "recording":
            self._update_item(item, summary)

    def _open(self, item):
        if summary := item.data(_ROLE):
            self.session_requested.emit(summary)

    def _menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None or not (summary := item.data(_ROLE)):
            return
        menu = QtWidgets.QMenu(self)
        folder = QtCore.QUrl.fromLocalFile(str(summary.path.parent))
        menu.addAction("Open folder", lambda: QtGui.QDesktopServices.openUrl(folder))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.list.viewport().mapToGlobal(pos))
