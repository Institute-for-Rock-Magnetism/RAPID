"""VB6's Hole Sample List: every cup with its sample, and the picker its Insert Sample opened."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

_PAIR_WIDTH = 130
_CUP_WIDTH = 42
_FILLS = {"Pending": "#FFFFFF", "Rerun": "#FFFFFF", "Running": "#FFE7AE", "Up Captured": "#FFE7AE",
          "Done": "#DDF3E6", "Error": "#FEE2E2", "Aborted": "#FEE2E2", "Interrupted": "#FFF3D1",
          "Skipped": "#EFEBEC"}
_CUP = QtCore.Qt.ItemDataRole.UserRole


class CupGrid(QtWidgets.QTableWidget):
    """Hole and Sample columns running down, then across. A click asks for the cup's menu, as in VB6.

    Shift-click and dragging select in cup order, also from one column into the next. Ctrl-click adds
    or drops one cup. The menu and the Delete key then act on every selected cup.
    """

    menu_requested = QtCore.Signal(object, QtCore.QPoint)
    delete_requested = QtCore.Signal(object)

    def __init__(self) -> None:
        super().__init__(0, 0)
        self._cups: tuple[int, ...] = ()
        self._holes: frozenset[int] = frozenset()
        self._samples: dict[int, list[tuple[str, str]]] = {}
        self._items: dict[int, QtWidgets.QTableWidgetItem] = {}
        self.setAccessibleName("Cups and samples")
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self._anchor: int | None = None  # where Shift-click and dragging start
        self._kept: set[int] = set()  # cups a Ctrl-drag adds to
        self._pressed = self._opens_menu = False
        self.setWordWrap(False)
        self.setTextElideMode(QtCore.Qt.TextElideMode.ElideMiddle)
        self.verticalHeader().hide()
        self.verticalHeader().setMinimumSectionSize(18)
        self.verticalHeader().setDefaultSectionSize(22)
        self.horizontalHeader().setHighlightSections(False)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet(
            "QTableWidget { border: 1px solid rgba(122,2,25,0.14); border-radius: 10px; font-size: 12px;"
            " gridline-color: rgba(122,2,25,0.10);"
            " selection-background-color: rgba(122,2,25,0.20); selection-color: #2b2326; }"
            "QTableWidget::item { padding: 0px 4px; }")

    def set_tray(self, cups, holes) -> None:
        cups, holes = tuple(cups), frozenset(holes)
        if (cups, holes) != (self._cups, self._holes):
            self._cups, self._holes = cups, holes
            self._arrange()

    def set_samples(self, samples: dict[int, list[tuple[str, str]]]) -> None:
        """``{cup: [(sample, status)]}``. More than one sample in a cup is shown in red."""
        if samples == self._samples:
            return
        changed = {cup for cup in {*samples, *self._samples} if samples.get(cup) != self._samples.get(cup)}
        self._samples = {cup: list(held) for cup, held in samples.items()}
        for cup in changed & set(self._items):
            self._fill(cup)

    def text_at(self, cup: int) -> str:
        return self._items[cup].text()

    def current_cup(self) -> int | None:
        item = self.currentItem()
        return None if item is None else item.data(_CUP)

    def select_cup(self, cup: int) -> None:
        self.select_cups((cup,), current=cup)

    def selected_cups(self) -> list[int]:
        return sorted({item.data(_CUP) for item in self.selectedItems()} - self._holes - {None})

    def select_cups(self, cups, *, current: int | None = None) -> None:
        selection = QtCore.QItemSelection()
        for cup in set(cups) & set(self._items) - self._holes:
            index = self.indexFromItem(self._items[cup])
            selection.select(index, index)
        Flag = QtCore.QItemSelectionModel.SelectionFlag
        if current in self._items:
            self._anchor = current
            self.setCurrentItem(self._items[current], Flag.NoUpdate)
        self.selectionModel().select(selection, Flag.ClearAndSelect)

    def _between(self, first: int, last: int) -> set[int]:
        return set(range(min(first, last), max(first, last) + 1))

    def _pairs(self) -> int:
        return max(1, min(10, self.viewport().width() // _PAIR_WIDTH))

    def _arrange(self) -> None:
        current, chosen = self.current_cup(), self.selected_cups()
        pairs = self._pairs()
        rows = -(-len(self._cups) // pairs)
        self._items = {}
        self.clear()
        self.setRowCount(rows)
        self.setColumnCount(2 * pairs)
        self.setHorizontalHeaderLabels(["Cup", "Sample"] * pairs)
        for column in range(2 * pairs):
            mode = QtWidgets.QHeaderView.ResizeMode
            self.horizontalHeader().setSectionResizeMode(column, mode.Stretch if column % 2 else mode.Fixed)
            if not column % 2:
                self.setColumnWidth(column, _CUP_WIDTH)
        muted = QtGui.QColor("#7d6f72")
        for index, cup in enumerate(self._cups):
            row, column = index % rows, 2 * (index // rows)
            number, sample = QtWidgets.QTableWidgetItem(str(cup)), QtWidgets.QTableWidgetItem()
            number.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            number.setForeground(muted)
            number.setBackground(QtGui.QColor("#F7F1F2"))
            for item in (number, sample):
                item.setData(_CUP, cup)
            self.setItem(row, column, number)
            self.setItem(row, column + 1, sample)
            self._items[cup] = sample
            self._fill(cup)
        for index in range(len(self._cups), rows * pairs):  # past the last cup
            for column in (0, 1):
                blank = QtWidgets.QTableWidgetItem()
                blank.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
                self.setItem(index % rows, 2 * (index // rows) + column, blank)
        if chosen or current is not None:
            anchor = self._anchor
            self.select_cups(chosen, current=current)
            self._anchor = anchor

    def _fill(self, cup: int) -> None:
        item = self._items[cup]
        if cup in self._holes:
            item.setText("----------")
            item.setToolTip(f"{cup} is the open hole. It never holds a sample.")
            item.setForeground(QtGui.QColor("#7d6f72"))
            return
        held = self._samples.get(cup, [])
        item.setText(" / ".join(name for name, _status in held))
        clash = len(held) > 1
        status = held[0][1] if held else ""
        item.setBackground(QtGui.QColor("#FEE2E2" if clash else _FILLS.get(status, "#FFFFFF")))
        item.setForeground(QtGui.QColor("#B91C1C" if clash else "#7d6f72" if status == "Skipped" else "#2b2326"))
        font = item.font()
        font.setStrikeOut(status == "Skipped" and not clash)
        item.setFont(font)
        item.setToolTip(f"Cup {cup} has {len(held)} samples. Delete all but one." if clash
                        else f"Cup {cup}: {held[0][0]}, {status}" if held else f"Cup {cup} is empty")

    def _cup_at(self, pos: QtCore.QPoint) -> int | None:
        item = self.itemAt(pos)
        return None if item is None else item.data(_CUP)

    def _ask(self, cup: int | None) -> None:
        cups = self.selected_cups()
        if cups and cup in self._items:
            corner = self.visualItemRect(self._items[cup]).bottomLeft()
            self.menu_requested.emit(cups, self.viewport().mapToGlobal(corner))

    def mousePressEvent(self, event) -> None:
        cup, Key = self._cup_at(event.position().toPoint()), QtCore.Qt.KeyboardModifier
        if cup is None:
            self._pressed = self._opens_menu = False
            return
        held = event.modifiers()
        if event.button() == QtCore.Qt.MouseButton.RightButton:
            if cup not in self.selected_cups():
                self.select_cup(cup)
            if cup not in self._holes:
                self._ask(cup)
            return
        if event.button() != QtCore.Qt.MouseButton.LeftButton:
            return
        self._pressed, self._opens_menu, self._kept = True, False, set()
        chosen = set(self.selected_cups())
        if held & Key.ShiftModifier and self._anchor is not None:
            self._kept = chosen if held & Key.ControlModifier else set()
            anchor = self._anchor
            self.select_cups(self._kept | self._between(anchor, cup), current=cup)
            self._anchor = anchor
        elif held & Key.ControlModifier:
            self._kept = chosen - {cup}
            self.select_cups(chosen ^ {cup}, current=cup)
        else:
            self._opens_menu = cup not in self._holes
            self.select_cup(cup)
        self.setFocus(QtCore.Qt.FocusReason.MouseFocusReason)

    def mouseMoveEvent(self, event) -> None:
        cup = self._cup_at(event.position().toPoint())
        if not self._pressed or cup is None or cup == self.current_cup():
            return
        self._opens_menu = False
        anchor = self._anchor
        self.select_cups(self._kept | self._between(anchor, cup), current=cup)
        self._anchor = anchor

    def mouseReleaseEvent(self, _event) -> None:
        opens, self._pressed, self._opens_menu = self._opens_menu, False, False
        if opens:
            self._ask(self.current_cup())

    def mouseDoubleClickEvent(self, event) -> None:
        self.mousePressEvent(event)

    def keyPressEvent(self, event) -> None:
        cups, key = self.selected_cups(), event.key()
        if event.matches(QtGui.QKeySequence.StandardKey.SelectAll):
            self.select_cups([cup for cup, held in self._samples.items() if held])
        elif cups and key == QtCore.Qt.Key.Key_Delete:
            self.delete_requested.emit(cups)
        elif key in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            self._ask(self.current_cup())
        else:
            super().keyPressEvent(event)
            if not event.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier:
                self._anchor = self.current_cup()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._cups and self._pairs() != self.columnCount() // 2:
            self._arrange()


class SamplePicker(QtWidgets.QDialog):
    """Choose one registered sample. VB6's version hung when it was closed without a choice."""

    def __init__(self, parent, cup: int, samples) -> None:
        """``samples`` holds ``(sample, sample set, current cup or None, payload)``."""
        super().__init__(parent)
        self.setWindowTitle(f"Insert sample in cup {cup}")
        self.resize(460, 440)
        self._samples = list(samples)
        column = QtWidgets.QVBoxLayout(self)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search samples")
        self.search.setClearButtonEnabled(True)
        column.addWidget(self.search)
        self.table = QtWidgets.QTableWidget(len(self._samples), 3)
        self.table.setAccessibleName("Registered samples")
        self.table.setHorizontalHeaderLabels(["Sample", "Sample set", "Now in"])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        for row, (name, sample_set, now, _payload) in enumerate(self._samples):
            for place, text in enumerate((name, sample_set, "" if now is None else f"cup {now}")):
                self.table.setItem(row, place, QtWidgets.QTableWidgetItem(text))
        column.addWidget(self.table, 1)
        column.addWidget(QtWidgets.QLabel("A sample that is already in a cup moves to this one."))
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        column.addWidget(self.buttons)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.table.cellDoubleClicked.connect(lambda *_: self.accept())
        self.search.textChanged.connect(self._filter)
        first = next((row for row, sample in enumerate(self._samples) if sample[2] is None), None)
        if first is not None:
            self.table.selectRow(first)
        self._selection_changed()

    def chosen(self):
        rows = [index.row() for index in self.table.selectionModel().selectedRows()
                if not self.table.isRowHidden(index.row())]
        return self._samples[rows[0]] if rows else None

    def _selection_changed(self) -> None:
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(self.chosen() is not None)

    def _filter(self, text: str) -> None:
        text = text.strip().casefold()
        for row, (name, sample_set, _now, _payload) in enumerate(self._samples):
            self.table.setRowHidden(row, text not in f"{name} {sample_set}".casefold())
        self._selection_changed()
