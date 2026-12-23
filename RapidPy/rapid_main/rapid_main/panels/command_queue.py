"""VB6's Command Queue window and the run log, for the Sample Queue and Live Measure pages."""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.run_record import DONE, FAILED, MEANINGS, RUNNING, SKIPPED, STOPPED, RunRecord

_MARKS = {DONE: '✓ Done', RUNNING: '▶ Running', FAILED: '✕ Error', STOPPED: '■ Stopped', SKIPPED: 'Not run'}
_FILLS = {RUNNING: '#FFE7AE', FAILED: '#FEE2E2', STOPPED: '#FFF3D1'}
TAB_KEY = 'ui/live_run_tab'


class CommandTable(QtWidgets.QTableWidget):
    """#, Command, Hole, File and Sample as in VB6, plus how far the run has come."""

    HEADERS = ('#', 'Command', 'Cup', 'Sample', 'Status', 'File')

    def __init__(self, record: RunRecord) -> None:
        super().__init__(0, len(self.HEADERS))
        self._record = record
        self._shown: tuple = ()
        self.setAccessibleName('Command queue')
        self.setHorizontalHeaderLabels(self.HEADERS)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(24)
        self.setShowGrid(False)
        self.setStyleSheet('font-size: 12px;')
        header = self.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(28)
        record.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        rows = self._record.rows
        if rows != self._shown:
            self._shown = rows
            self.setRowCount(len(rows))
            for place, row in enumerate(rows):
                values = (str(place + 1), row.command, row.hole, row.sample, '', row.file)
                for column, text in enumerate(values):
                    item = QtWidgets.QTableWidgetItem(text)
                    item.setToolTip(MEANINGS.get(row.command, '') + (f'\nSteps: {row.steps}' if row.steps else ''))
                    if column in (0, 2):
                        item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                    self.setItem(place, column, item)
        for place, state in enumerate(self._record.states):
            self.item(place, 4).setText(_MARKS.get(state, state))
            fill = QtGui.QBrush(QtGui.QColor(_FILLS[state])) if state in _FILLS else QtGui.QBrush()
            ink = QtGui.QColor('#7d6f72' if state in (DONE, SKIPPED) else '#2b2326')
            for column in range(self.columnCount()):
                self.item(place, column).setBackground(fill)
                self.item(place, column).setForeground(ink)
        if self._record.active and RUNNING in self._record.states:
            self.scrollToItem(self.item(self._record.states.index(RUNNING), 0),
                              QtWidgets.QAbstractItemView.ScrollHint.PositionAtCenter)


class RunLogView(QtWidgets.QPlainTextEdit):
    def __init__(self, record: RunRecord) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setAccessibleName('Run log')
        self.setMaximumBlockCount(2000)
        self.setPlaceholderText('Each step appears here with its time once the changer starts.')
        self.setStyleSheet('font-size: 12px;')
        self.setPlainText('\n'.join(record.lines))
        record.logged.connect(self.appendPlainText)


class RunSummary(QtWidgets.QLabel):
    """The current command and the next one."""

    def __init__(self, record: RunRecord) -> None:
        super().__init__()
        self._record = record
        self.setWordWrap(True)
        self.setAccessibleName('Current command')
        self.setStyleSheet('font-size: 12px; font-weight: 600; color: #2b2326; background: transparent;')
        record.changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        self.setText(self._record.summary())


class RunTabs(QtWidgets.QWidget):
    """Live Measure's run panel: commands, log and finished results in one place."""

    def __init__(self, record: RunRecord, results: QtWidgets.QWidget) -> None:
        super().__init__()
        self._settings = None
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(5)
        self.summary = RunSummary(record)
        column.addWidget(self.summary)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.pages = QtWidgets.QStackedWidget()
        self.group = QtWidgets.QButtonGroup(self)
        self.commands, self.log = CommandTable(record), RunLogView(record)
        for index, (name, page) in enumerate((('Commands', self.commands), ('Log', self.log), ('Results', results))):
            button = QtWidgets.QPushButton(name)
            button.setCheckable(True)
            button.setAccessibleName(f'Show {name.lower()} of this run')
            button.setStyleSheet('QPushButton { padding: 2px 12px; border-radius: 9px; font-size: 12px; }'
                                 'QPushButton:checked { background: rgba(122,2,25,0.12); color: #7A0219;'
                                 ' border: 1px solid rgba(122,2,25,0.65); font-weight: 650; }')
            self.group.addButton(button, index)
            self.pages.addWidget(page)
            row.addWidget(button)
        row.addStretch(1)
        column.addLayout(row)
        column.addWidget(self.pages, 1)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(self._chosen)

    def _chosen(self, index: int) -> None:
        self.pages.setCurrentIndex(index)
        if self._settings is not None:
            self._settings.setValue(TAB_KEY, index)

    def use_settings(self, settings) -> None:
        """Open on the tab the operator used last."""
        self._settings = settings
        try:
            index = int(settings.value(TAB_KEY, 0))
        except (TypeError, ValueError):
            index = 0
        if self.group.button(index) is not None:
            self.group.button(index).setChecked(True)
            self.pages.setCurrentIndex(index)
