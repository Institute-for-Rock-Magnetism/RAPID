from __future__ import annotations

import csv
import json
import os
import re
import uuid
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from rapidpy_common.flow_layout import FlowLayout

from rapid_main.changer_list import cups_from, sample_key, tray_cups
from rapid_main.panels.changer_edits import ChangerEdits, plural
from rapid_main.panels.command_queue import CommandTable, RunLogView, RunSummary
from rapid_main.panels.sample_loading import (
    LoadingHost, SamFilePage, caption, next_position, section_title, style_table,
)
from rapid_main.panels.stage_picker import CupViews
from rapid_main.printing import print_widget_snapshot
from rapid_main.queue_compiler import (QueueOptions, QueueSample, compile_queue, parse_queue_sequence, resolve_queue_samples,
                                       validate_queue_samples, validate_average_count)
from rapid_main.run_record import RunRecord, rows_for


# Sample table column definitions
_COLS = ["#", "Position", "Sample Name", "Sample Set", "Treatment Steps", "Status", "Index File", "Orientation", "Both Sides", "AvgSteps"]
_HEADINGS = ["#", "Cup", "Sample", "Sample set", "Step", "Status", "File", "Starts", "Both sides", "Blocks"]
_STAGE_KEY = "ui/changer_list_stage"
_QUEUE_FILE_SCHEMA = "rapidpy.sample_queue.v1"


class _LockedDelegate(QtWidgets.QStyledItemDelegate):
    """No cell can be typed over while a run is using the list."""

    def __init__(self, parent, busy) -> None:
        super().__init__(parent)
        self._busy = busy

    def createEditor(self, parent, option, index):
        return None if self._busy() else super().createEditor(parent, option, index)


class _FileNameDelegate(_LockedDelegate):
    """The index column holds the full path; show only the file name."""

    def displayText(self, value, locale) -> str:
        return Path(str(value)).name if value else ""


def _button_group() -> QtWidgets.QWidget:
    """A row of buttons that wraps as one unit."""
    group = QtWidgets.QWidget()
    row = QtWidgets.QHBoxLayout(group)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    return group


class _Pages(QtWidgets.QStackedWidget):
    """Ask only for the space the visible page needs."""

    def __init__(self) -> None:
        super().__init__()
        self.currentChanged.connect(self._page_changed)

    def _page_changed(self, index: int) -> None:
        # Qt sizes a stack for its tallest page. A page that isn't shown must not add height.
        policy = QtWidgets.QSizePolicy.Policy
        for row in range(self.count()):
            wanted = policy.Preferred if row == index else policy.Ignored
            self.widget(row).setSizePolicy(wanted, wanted)
        self.updateGeometry()

    def minimumSizeHint(self) -> QtCore.QSize:
        page = self.currentWidget()
        return super().minimumSizeHint() if page is None else page.minimumSizeHint()

    def sizeHint(self) -> QtCore.QSize:
        page = self.currentWidget()
        return super().sizeHint() if page is None else page.sizeHint()


class SampleQueuePanel(ChangerEdits, QtWidgets.QWidget):
    """Load samples and run the changer in VB6's order.

    Page 1 is VB6's Sample Index Registry, page 2 its Sample Settings and
    changer list, page 3 its Command Queue with the run log. Start changer,
    Pause and Halt stay in view above all three.
    """

    sample_index_requested = QtCore.Signal()
    samples_changed = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None, *, host: LoadingHost | None = None) -> None:
        super().__init__(parent)
        self._host = host or LoadingHost()
        self._full = False
        self._first_typed = self._offering = False
        self._undo: list[tuple[str, list[dict[str, str]]]] = []
        self.record = RunRecord(self, folder=self._host.log_folder)
        self._changed = QtCore.QTimer(self)
        self._changed.setSingleShot(True)
        self._changed.timeout.connect(self._samples_settled)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._files = SamFilePage(self._host)
        self._pages = _Pages()
        self._pages.addWidget(self._files)
        self._pages.addWidget(self._build_changer_page())
        self._pages.addWidget(self._build_command_page())
        root.addWidget(self._build_toolbar())
        self.vacuum_note = QtWidgets.QLabel("Vacuum has no grip sensor - watch the first pickups")
        self.vacuum_note.setContentsMargins(16, 6, 16, 0)
        self.vacuum_note.setStyleSheet("font-weight: bold;")
        self.vacuum_note.hide()
        root.addWidget(self.vacuum_note)

        body = QtWidgets.QVBoxLayout()
        body.setContentsMargins(16, 12, 16, 16)
        body.setSpacing(10)
        body.addWidget(self._build_recovery_note())
        body.addWidget(self._pages, 1)
        root.addLayout(body, 1)

        self._files.registry_changed.connect(self._refresh_sources)
        self._files.continue_requested.connect(lambda: self.show_page(1))
        self._files.clear_requested.connect(self._clear_registry)
        self._files.file_registered.connect(self._follow_registry)
        self._files.may_remove = self._may_remove_files
        self._files.refresh_registry()
        self._update_count()
        self.show_page(0)

    # Pages
    def show_page(self, index: int) -> None:
        """Show the SAM files (0), the changer list (1) or the command queue (2)."""
        self._pages.setCurrentIndex(index)
        self._step_buttons[index].setChecked(True)
        if index == 1:
            self._refresh_position()
            self._refresh_grid()
        elif index == 2:
            self.refresh_commands()
        elif self.isVisible():
            self._files.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._pages.currentIndex() == 0:
            self._files.start()

    def refresh_mode(self) -> None:
        """Follow a change of operating mode or station settings."""
        self._files.refresh_mode()
        self._refresh_position()
        self._refresh_grid()

    def sequence_changed(self) -> None:
        self._files.sequence_changed()
        if self._pages.currentIndex() == 2:
            self.refresh_commands()

    @property
    def files(self) -> SamFilePage:
        return self._files

    # Toolbar
    def _build_toolbar(self) -> QtWidgets.QFrame:
        bar = QtWidgets.QFrame()
        bar.setObjectName("header")
        hl = FlowLayout(bar, margin=8, h_spacing=18, v_spacing=8)
        hl.setContentsMargins(16, 8, 16, 8)
        steps, controls = _button_group(), _button_group()
        hl.addWidget(steps)
        hl.addWidget(controls)

        self._steps = QtWidgets.QButtonGroup(self)
        self._step_buttons: list[QtWidgets.QPushButton] = []
        for index, (text, tip) in enumerate((
                ("1  File Registry", "VB6's Sample Index Registry: find a SAM file, choose the step and add it to the registry."),
                ("2  Changer List", "VB6's Sample Settings: give the registered samples their cups and set the run options."),
                ("3  Command Queue", "VB6's Command Queue: check what will run, and follow the run and its log."))):
            button = QtWidgets.QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            button.setMinimumHeight(34)
            button.setStyleSheet(
                "QPushButton { padding: 5px 16px; border-radius: 14px; font-weight: 650; }"
                "QPushButton:checked { background: rgba(122,2,25,0.12); color: #7A0219;"
                " border: 1.5px solid rgba(122,2,25,0.65); }"
                "QPushButton:focus { border: 2px solid #C98A00; }")
            button.clicked.connect(lambda _on=False, page=index: self.show_page(page))
            self._steps.addButton(button)
            self._step_buttons.append(button)
            steps.layout().addWidget(button)

        self._run_btn = QtWidgets.QPushButton("4  Start changer")
        self._run_btn.setObjectName("accent")
        self._run_btn.setMinimumHeight(34)
        self._run_btn.setToolTip("Measure every sample in the changer list.")
        self._run_btn.clicked.connect(self._on_run_queue)
        controls.layout().addWidget(self._run_btn)

        self._pause_btn = QtWidgets.QPushButton("Pause")
        self._halt_btn = QtWidgets.QPushButton("Halt")
        self._pause_btn.clicked.connect(self._on_pause_queue)
        self._halt_btn.clicked.connect(self._on_halt_queue)
        self._rerun_btn = QtWidgets.QPushButton("Rerun failed")
        self._rerun_btn.clicked.connect(self._on_rerun_failed)
        for button in (self._pause_btn, self._halt_btn, self._rerun_btn):
            button.setMinimumHeight(34)
            controls.layout().addWidget(button)
        return bar

    def _build_recovery_note(self) -> QtWidgets.QFrame:
        """Ask for a decision when a run stopped between two steps of a sample."""
        self._recovery_note = QtWidgets.QFrame()
        self._recovery_note.setStyleSheet(
            "QFrame { background: #FFF3D1; border: 1px solid #C98A00; border-radius: 9px; }"
            "QLabel { border: none; background: transparent; color: #5B3A00; font-weight: 600; }")
        row = FlowLayout(self._recovery_note, margin=8, h_spacing=14, v_spacing=4)
        row.setContentsMargins(14, 8, 14, 8)
        choices = _button_group()
        self._recovery_text = QtWidgets.QLabel()
        self._recovery_text.setMinimumHeight(32)
        row.addWidget(self._recovery_text)
        for text, action in (("Run again", "rerun"), ("Skip", "skip"), ("Abort", "abort")):
            button = QtWidgets.QPushButton(text)
            button.setAccessibleName(f"{text} the interrupted samples")
            button.clicked.connect(lambda _on=False, choice=action: self.apply_interrupted_recovery(choice))
            choices.layout().addWidget(button)
        row.addWidget(choices)
        self._recovery_note.hide()
        return self._recovery_note

    # Changer page
    def _build_changer_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        self._changer_columns = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.LeftToRight, page)
        self._changer_columns.setContentsMargins(0, 0, 0, 0)
        self._changer_columns.setSpacing(12)
        self._changer_columns.addWidget(self._build_options_card(), 2)
        self._changer_columns.addWidget(self._build_table_card(), 5)
        return page

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        Direction = QtWidgets.QBoxLayout.Direction
        wanted = Direction.LeftToRight if event.size().width() >= 820 else Direction.TopToBottom
        if self._changer_columns.direction() != wanted:
            self._changer_columns.setDirection(wanted)
            self._files.set_columns(wanted)
            self._command_columns.setDirection(wanted)

    # Command queue page
    def _build_command_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        self._command_columns = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.LeftToRight, page)
        self._command_columns.setContentsMargins(0, 0, 0, 0)
        self._command_columns.setSpacing(12)
        for title, share in (("Command queue", 3), ("Run log", 2)):
            card = QtWidgets.QFrame()
            card.setObjectName("card")
            column = QtWidgets.QVBoxLayout(card)
            column.setContentsMargins(18, 14, 18, 16)
            column.setSpacing(9)
            column.addWidget(section_title(title))
            self._command_columns.addWidget(card, share)
            if share == 3:
                self._command_note = RunSummary(self.record)
                column.addWidget(self._command_note)
                self._commands = CommandTable(self.record)
                self._commands.setMinimumHeight(160)
                column.addWidget(self._commands, 1)
                self._commands.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
                self._commands.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
                self._delete_command_btn = QtWidgets.QPushButton("Delete")
                self._delete_command_btn.setToolTip(
                    "Don't measure the samples selected above. They stay in the changer list, marked Skipped.")
                self._delete_command_btn.setEnabled(False)
                self._delete_command_btn.clicked.connect(self.delete_commands)
                delete = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Delete, self._commands)
                delete.setContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
                delete.activated.connect(self.delete_commands)
                self._commands.itemSelectionChanged.connect(self._command_selection_changed)
                self.record.changed.connect(self._command_selection_changed)
                row = QtWidgets.QHBoxLayout()
                row.addWidget(self._delete_command_btn)
                row.addStretch(1)
                column.addLayout(row)
                continue
            self._run_log = RunLogView(self.record)
            self._run_log.setMinimumHeight(120)
            column.addWidget(self._run_log, 1)
            actions = QtWidgets.QHBoxLayout()
            self._log_folder_btn = QtWidgets.QPushButton("Open log folder")
            self._log_folder_btn.setToolTip("Every run is saved to a text file, one per day.")
            self._log_folder_btn.clicked.connect(self._open_log_folder)
            self._log_folder_btn.setVisible(self._host.log_folder is not None)
            actions.addWidget(self._log_folder_btn)
            actions.addStretch(1)
            column.addLayout(actions)
        return page

    def _selected_samples(self) -> list[int]:
        """Changer list rows behind the selected Meas commands."""
        found = set()
        for index in self._commands.selectionModel().selectedRows():
            command = self.record.rows[index.row()] if index.row() < len(self.record.rows) else None
            if command is not None and command.command == "Meas":
                found.update(row for row in self.rows_in(_parse_hole(command.hole)[0])
                             if self._safe_cell(row, 2) == command.sample)
        return sorted(found)

    def _command_selection_changed(self) -> None:
        self._delete_command_btn.setEnabled(
            not self.record.active and not self.record.finished and bool(self._selected_samples()))

    def delete_commands(self) -> int:
        """VB6's Delete in the Command Queue. RAPID drops both directions of the sample together."""
        rows = [] if self._busy() or self.record.active or self.record.finished else self._selected_samples()
        if rows:
            self._remember(f"Took {plural(len(rows))} out of the command queue")
            for row in rows:
                self._set_status(row, "Skipped")
            self.refresh_commands()
            self._host.message(f"{plural(len(rows))} won't be measured. Undo in the Changer List brings "
                               f"{'it' if len(rows) == 1 else 'them'} back.")
        return len(rows)

    def _open_log_folder(self) -> None:
        try:
            folder = Path(self._host.log_folder())
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QtWidgets.QMessageBox.warning(self, "Run log", str(exc))
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(folder)))

    def refresh_commands(self) -> None:
        """List what Start changer would run now. It compiles the list again when it starts."""
        if self.record.active:
            return
        samples, errors = _read_queue_rows(self._table)
        if not samples and not errors and self._table.rowCount() and self.record.finished:
            return  # everything is measured: keep showing the finished run
        problem = "; ".join(errors)
        rows = ()
        if samples and not errors:
            try:
                samples = resolve_queue_samples(samples, self._host.sequence())
                rows = rows_for(compile_queue(samples, self._run_options(self.window()), strict=True), samples)
            except ValueError as exc:
                problem = str(exc)
        self.record.plan(rows)
        if problem:
            self._command_note.setText(f"Fix the changer list first: {problem}")
        else:
            self._command_note.refresh()

    def _build_options_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        column = QtWidgets.QVBoxLayout(card)
        column.setContentsMargins(18, 14, 18, 16)
        column.setSpacing(10)
        column.addWidget(section_title("Add samples"))

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        self._source_box = QtWidgets.QComboBox()
        self._source_box.setAccessibleName("Samples from file")
        self._source_box.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._source_box.setMinimumContentsLength(12)
        self._source_box.currentIndexChanged.connect(self._refresh_position)
        self._first_spin = QtWidgets.QSpinBox()
        self._first_spin.setAccessibleName("Position of first sample")
        self._first_spin.setRange(1, 100)
        self._first_spin.valueChanged.connect(self._first_changed)
        grid.addWidget(caption("From file"), 0, 0)
        grid.addWidget(self._source_box, 0, 1)
        grid.addWidget(caption("First sample in cup"), 1, 0)
        grid.addWidget(self._first_spin, 1, 1)

        def choice(row: int, title: str, options: list[str]) -> list[QtWidgets.QRadioButton]:
            holder = QtWidgets.QWidget()
            group = QtWidgets.QButtonGroup(holder)
            flow = FlowLayout(holder, margin=0, h_spacing=14, v_spacing=2)
            radios = [QtWidgets.QRadioButton(text) for text in options]
            radios[0].setChecked(True)
            for radio in radios:
                radio.setAccessibleName(f"{title}: {radio.text()}")
                group.addButton(radio)
                flow.addWidget(radio)
            grid.addWidget(caption(title), row, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            grid.addWidget(holder, row, 1)
            return radios

        self._order_radios = choice(2, "Load order", ["Ascending", "Descending"])
        column.addLayout(grid)
        self._order_radios[0].toggled.connect(self._order_changed)
        self._placement = caption()
        self._placement.setWordWrap(True)
        column.addWidget(self._placement)
        self._add_list_btn = QtWidgets.QPushButton("Add to changer list")
        self._add_list_btn.setObjectName("accent")
        self._add_list_btn.setMinimumHeight(36)
        self._add_list_btn.clicked.connect(self.add_to_list)
        column.addWidget(self._add_list_btn)

        line = QtWidgets.QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: rgba(122,2,25,0.14); border: none;")
        column.addSpacing(4)
        column.addWidget(line)
        column.addSpacing(2)
        column.addWidget(section_title("Run options"))
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        self._reload_radios = choice(0, "Reload position", ["Return to start", "Leave at end"])
        self._final_radios = choice(1, "Final position", ["Return to start", "Leave at end"])
        self._holder_radios = choice(2, "Holder between samples", ["Repeat (weak)", "Skip (strong)"])
        self._holder_radios[0].setToolTip("Measure the empty holder again during the run. Use it for weak samples.")
        self._holder_radios[1].setToolTip("Measure the holder only at the start. Use it for strong samples.")
        self._holder_every = QtWidgets.QSpinBox()
        self._holder_every.setAccessibleName("Samples between holder measurements")
        self._holder_every.setRange(1, 1000)
        self._holder_every.setValue(10)  # VB6's default
        self._holder_every.setSuffix(" samples")
        self._holder_radios[0].toggled.connect(self._holder_every.setEnabled)
        grid.addWidget(caption("Measure holder every"), 3, 0)
        grid.addWidget(self._holder_every, 3, 1)
        column.addLayout(grid)
        column.addStretch(1)
        return card

    def _build_table_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        cl = QtWidgets.QVBoxLayout(card)
        cl.setContentsMargins(18, 14, 18, 16)
        cl.setSpacing(9)
        heading = QtWidgets.QHBoxLayout()
        heading.addWidget(section_title("Changer list"))
        self._count_lbl = caption("0 samples")
        self._count_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        heading.addWidget(self._count_lbl, 1)
        self._cups_btn = QtWidgets.QPushButton("Cups")
        self._cups_btn.setToolTip("Every cup and its sample, as in VB6. Click a cup to change it.")
        self._details_btn = QtWidgets.QPushButton("Details")
        self._details_btn.setToolTip("One line for each sample, with its step, status and file.")
        self._view_group = QtWidgets.QButtonGroup(self)
        for button in (self._cups_btn, self._details_btn):
            button.setCheckable(True)
            button.setStyleSheet("QPushButton { padding: 3px 12px; border-radius: 11px; font-size: 12px; }"
                                 "QPushButton:checked { background: rgba(122,2,25,0.12); color: #7A0219;"
                                 " border: 1.5px solid rgba(122,2,25,0.65); }")
            self._view_group.addButton(button)
            heading.addWidget(button)
        self._cups_btn.setChecked(True)
        self._stage_btn = QtWidgets.QPushButton("XY stage")
        self._stage_btn.setCheckable(True)
        self._stage_btn.setStyleSheet(self._cups_btn.styleSheet())
        self._stage_btn.setToolTip("Show the tray beside the cups. It needs a wide or tall enough page.")
        heading.insertWidget(2, self._stage_btn)
        self._view_group.buttonClicked.connect(lambda _button: (self._refresh_grid(), self._show_selection()))
        cl.addLayout(heading)
        self._outside = caption()
        self._outside.setStyleSheet("color: #B91C1C; font-weight: 600; font-size: 12px; background: transparent;")
        self._outside.setWordWrap(True)
        self._outside.hide()
        cl.addWidget(self._outside)
        self._cup_views = CupViews()
        self._grid, self.stage = self._cup_views.grid, self._cup_views.stage
        self._cup_views.menu_requested.connect(self._show_cup_menu)
        self._cup_views.room_changed.connect(self._stage_btn.setEnabled)
        settings = self._host.settings
        shown = settings is None or settings.value(_STAGE_KEY, True, type=bool)
        self._stage_btn.setChecked(shown)
        self._cup_views.set_stage_wanted(shown)
        self._stage_btn.toggled.connect(self._stage_toggled)
        self._grid.delete_requested.connect(self.empty_cups)
        self._grid.itemSelectionChanged.connect(self._show_selection)

        self._table = QtWidgets.QTableWidget(0, len(_COLS))
        self._table.setAccessibleName("Changer list")
        self._table.setHorizontalHeaderLabels(_HEADINGS)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        header.setMinimumSectionSize(44)
        header.moveSection(5, 3)  # status beside the sample name, so it stays in view
        header.moveSection(header.visualIndex(4), 4)
        self._table.horizontalHeaderItem(8).setToolTip('Adds a Down pass after Up for a one-step file. Starting Down runs only Down.')
        self._table.horizontalHeaderItem(9).setToolTip('Complete accepted acquisition blocks per treatment. The holder uses the largest file count.')
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.DoubleClicked)
        self._table.setItemDelegate(_LockedDelegate(self._table, self._host.busy))
        self._table.setItemDelegateForColumn(6, _FileNameDelegate(self._table, self._host.busy))
        self._table.setMinimumHeight(160)
        style_table(self._table)
        self._table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._context_menu)
        self._table.model().rowsInserted.connect(self._update_count)
        self._table.model().rowsRemoved.connect(self._update_count)
        self._table.model().dataChanged.connect(lambda *_: self._changed.start())
        self._list_views = QtWidgets.QStackedWidget()
        self._list_views.addWidget(self._cup_views)
        self._list_views.addWidget(self._table)
        self._list_views.setCurrentIndex(1)
        self._table.itemSelectionChanged.connect(self._show_selection)
        delete = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Delete, self._table)
        delete.setContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(lambda: self.delete_rows(self._selected_rows()))
        cl.addWidget(self._list_views, 1)

        actions = QtWidgets.QWidget()
        row = FlowLayout(actions, margin=0, h_spacing=8, v_spacing=6)
        self._clear_btn = QtWidgets.QPushButton("Clear list")
        self._clear_btn.clicked.connect(self._ask_clear_list)
        self._undo_btn = QtWidgets.QPushButton("Undo")
        self._undo_btn.setEnabled(False)
        self._undo_btn.clicked.connect(self.undo_edit)
        undo = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Undo, card)
        undo.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        undo.activated.connect(self.undo_edit)
        self._add_btn = QtWidgets.QPushButton("Add one sample")
        self._add_btn.clicked.connect(lambda: self._add_sample_dialog())
        self._load_index_btn = QtWidgets.QPushButton("Pick from a file")
        self._load_index_btn.setToolTip("Choose one sample from a SAM or CSV file and type its cup.")
        self._load_index_btn.clicked.connect(self.sample_index_requested.emit)
        self._print_btn = QtWidgets.QPushButton("Print list")
        self._print_btn.clicked.connect(self._print_queue)
        self._more_btn = QtWidgets.QPushButton("More")
        more = QtWidgets.QMenu(self._more_btn)
        more.addAction("Number cups in order…", self._make_positions_sequential)
        more.addAction("Save list to a file…", self._export_queue)
        more.addAction("Open a saved list…", self._import_queue)
        self._more_btn.setMenu(more)
        for button in (self._undo_btn, self._clear_btn, self._load_index_btn, self._add_btn, self._print_btn, self._more_btn):
            row.addWidget(button)
        cl.addWidget(actions)
        self._send_btn = QtWidgets.QPushButton("Send list to command queue")
        self._send_btn.setObjectName("accent")
        self._send_btn.setMinimumHeight(36)
        self._send_btn.setToolTip("Check the commands in order. Nothing moves until you press Start changer.")
        self._send_btn.clicked.connect(lambda: self.show_page(2))
        cl.addWidget(self._send_btn)
        return card

    def _stage_toggled(self, shown: bool) -> None:
        self._cup_views.set_stage_wanted(shown)
        if self._host.settings is not None:
            self._host.settings.setValue(_STAGE_KEY, shown)

    # Filling the changer
    def _refresh_sources(self) -> None:
        """List the registered files, as VB6's "From file" did, with [All] first."""
        files = self._files.registered()
        known = {self._source_box.itemData(row) for row in range(self._source_box.count())}
        # A newly registered file brings the choice back to [All]; listed files are skipped anyway.
        current = self._source_box.currentData() if {str(path) for path in files} <= known else ""
        self._source_box.blockSignals(True)
        self._source_box.clear()
        if len(files) > 1:
            self._source_box.addItem("[All]", "")
        for path in files:
            self._source_box.addItem(path.stem, str(path))
            self._source_box.setItemData(self._source_box.count() - 1, str(path), QtCore.Qt.ItemDataRole.ToolTipRole)
        self._source_box.setCurrentIndex(max(0, self._source_box.findData(current)))
        self._source_box.blockSignals(False)
        self._refresh_position()

    def _chosen_files(self) -> list[Path]:
        """The files Add would place: with [All], only those with samples not in the list yet."""
        chosen = self._source_box.currentData()
        if chosen is None:
            return []
        if chosen:
            return [Path(chosen)]
        return [path for path in self._files.registered() if self._missing(path) != 0]

    def _missing(self, path: Path) -> int | None:
        """How many of a file's samples are not in the changer list, or ``None`` if it can't be read."""
        names = self._files.sample_names(path)
        if names is None:
            return None
        listed = self._listed()
        return sum(sample_key(str(path), "", name) not in listed for name in names)

    def _occupied(self) -> set[int]:
        holes = (_parse_hole(self._safe_cell(row, 1)) for row in range(self._table.rowCount()))
        return {hole for hole, error in holes if error is None}

    def _offer(self, geometry) -> int | None:
        """The cup after the last one in use, else the first empty one, else ``None``."""
        ascending, used = self._order_radios[0].isChecked(), self._occupied()
        first = next_position(geometry, used, ascending=ascending)
        if first is None:
            edge = geometry.slot_min if ascending else geometry.slot_max
            first = next(iter(cups_from(geometry, edge, ascending=ascending, skip=used)), None)
        return first

    def _first_changed(self, *_args) -> None:
        if not self._offering:
            self._first_typed = True  # keep the operator's cup until it has been used
        self._describe_placement()

    def _order_changed(self, *_args) -> None:
        self._first_typed = False
        self._refresh_position()

    def _refresh_position(self, *_args) -> None:
        """Offer the next cup for the chosen load order, unless the operator chose one."""
        self._full = False
        if self._host.geometry is None:
            self._describe_placement()
            return
        try:
            geometry = self._host.geometry()
        except (ValueError, AttributeError, TypeError) as exc:
            self._add_list_btn.setEnabled(False)
            self._placement.setText(f"The changer isn't calibrated: {exc}")
            return
        first = self._offer(geometry)
        self._full = first is None
        self._offering = True
        try:
            self._first_spin.setRange(geometry.slot_min, geometry.slot_max)
            if first is not None and not self._first_typed:
                self._first_spin.setValue(first)
        finally:
            self._offering = False
        self._describe_placement()

    def _describe_placement(self, *_args) -> None:
        files = self._chosen_files()
        counts = [self._missing(path) for path in files]
        self._add_list_btn.setEnabled(bool(files) and None not in counts and self._host.place is not None)
        first = self._first_spin.value()
        self._preview_placement(files if None not in counts else [], first)
        if self._source_box.count() == 0:
            self._placement.setText("No files in the registry yet. Load SAM files first.")
        elif not files:
            self._placement.setText("Every registered file is in the changer list.")
        elif None in counts:
            self._placement.setText("A registered file is missing or can't be read. Check the registry.")
        elif not sum(counts):
            self._placement.setText(f"{files[0].stem} is in the changer list. Add it again to move it to cup {first}.")
        elif self._full:
            self._placement.setText("The changer is full.")
        else:
            total = sum(counts)
            way = "up" if self._order_radios[0].isChecked() else "down"
            self._placement.setText(f"{plural(total)} from cup {first} {way}. The open hole is skipped.")

    def _preview_placement(self, files, first: int) -> None:
        """Mark on the stage the cups Add would fill, naming each sample in its tooltip."""
        geometry = self._geometry() if files else None
        listed = self._listed()
        names = [name for path in files for name in self._files.sample_names(path) or ()
                 if sample_key(str(path), "", name) not in listed]
        if geometry is None or not names:
            self.stage.set_marked(())
            return
        cups = cups_from(geometry, first, ascending=self._order_radios[0].isChecked())
        held = self.changer_cups()
        self.stage.set_marked((cup for cup, _name in zip(cups, names)), {
            cup: f"Cup {cup} · next: {name}" + (f" · now {held[cup][0]}" if cup in held else "")
            for cup, name in zip(cups, names)})

    def add_to_list(self) -> bool:
        """Give the chosen files' samples their cups."""
        if self._busy():
            return False
        chosen = self._chosen_files()
        try:
            if self._full and any(self._missing(path) for path in chosen):
                if self._choose("Changer full", "Every cup has a sample. Clear the changer list?", ["Clear list"]) == 0:
                    self._first_typed = False
                    self._edit("Cleared the changer list", [])
                return False
            files = [self._files.load_registered(path) for path in chosen]
            count = self._host.place(files, self._first_spin.value(), ascending=self._order_radios[0].isChecked())
        except (OSError, RuntimeError, ValueError, csv.Error) as exc:
            QtWidgets.QMessageBox.warning(self, "Add to changer list", str(exc))
            return False
        if not count:
            return False
        self._first_typed = False
        self._refresh_position()
        self._host.message(f"Added {plural(count)}. Load the tray in this order, then send the list to the command queue.")
        return True

    def _clear_registry(self) -> None:
        """VB6's Clear registry also emptied the changer list, so ask when that would lose rows."""
        if self._busy():
            return
        if self._table.rowCount() and QtWidgets.QMessageBox.question(
                self, "Clear registry", "This also clears the changer list. Clear both?",
        ) != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self.start_empty()

    def start_empty(self) -> None:
        """Clear the registry and the changer list without asking, for a new session."""
        self._clear_table()
        self.forget_edits()
        self._first_typed = False
        self._files.clear_registry()
        self._refresh_grid()

    def _busy(self) -> bool:
        if not self._host.busy():
            return False
        self._host.message("Wait for the run to finish before changing the list.")
        return True

    def _ask_clear_list(self) -> None:
        if self._busy():
            return
        rows = self._table.rowCount()
        if rows and QtWidgets.QMessageBox.question(
                self, "Clear list", f"Remove all {rows} samples from the changer list? Saved data is kept.",
        ) == QtWidgets.QMessageBox.StandardButton.Yes:
            self._first_typed = False
            self._edit("Cleared the changer list", [])

    def _samples_settled(self) -> None:
        waiting = len(self.interrupted_sample_names())
        self._recovery_text.setText(
            f"{waiting} sample{'s were' if waiting != 1 else ' was'} interrupted. What should happen next?")
        self._recovery_note.setVisible(bool(waiting))
        failed = any(self._safe_cell(row, 5) == "Error" for row in range(self._table.rowCount()))
        self._rerun_btn.setVisible(failed)
        self._refresh_position()
        self._refresh_grid()
        if self._pages.currentIndex() == 2 and not self.record.finished or not self._table.rowCount():
            self.refresh_commands()
        self.samples_changed.emit()

    def changer_cups(self) -> dict[int, tuple[str, str]]:
        """Return ``{cup: (sample name, status)}`` for the stage views."""
        cups = {}
        for row in range(self._table.rowCount()):
            hole, error = _parse_hole(self._safe_cell(row, 1))
            if error is None:
                cups[hole] = (self._safe_cell(row, 2), self._safe_cell(row, 5))
        return cups

    def _add_sample_row(
        self,
        num: int,
        pos: str,
        name: str,
        sample_set: str,
        treatment: str,
        status: str,
    ) -> None:
        row = self._table.rowCount()
        self._table.insertRow(row)
        for col, text in enumerate([str(num), pos, name, sample_set, treatment, status]):
            item = QtWidgets.QTableWidgetItem(text)
            if col in (0, 5):
                item.setTextAlignment(QtCore.Qt.AlignCenter)
            self._table.setItem(row, col, item)
        self._set_status(row, status)
        self._set_file_settings(row)

    def _set_file_settings(self, row: int, source_file: str = '', orientation: str = 'Up', both_sides: str = 'No', avg_steps: str = '1') -> None:
        for column, value in zip((6, 7, 8, 9), (source_file, orientation, both_sides, str(avg_steps))):
            item = QtWidgets.QTableWidgetItem(value)
            item.setToolTip(value if column == 6 else ('Up or Down' if column == 7 else ('Yes or No' if column == 8 else 'Complete acquisition blocks: 1 to 32767')))
            self._table.setItem(row, column, item)

    def _insert_sample_row(
        self,
        row: int,
        *,
        position: str,
        name: str,
        sample_set: str,
        treatment: str,
        status: str = "Pending",
        source_file: str = '',
        do_up: bool = True,
        do_both: bool = False,
        avg_steps: int = 1,
    ) -> None:
        row = max(0, min(int(row), self._table.rowCount()))
        self._table.insertRow(row)
        values = [str(row + 1), position, name, sample_set, treatment, status]
        for col, text in enumerate(values):
            item = QtWidgets.QTableWidgetItem(text)
            if col in (0, 5):
                item.setTextAlignment(QtCore.Qt.AlignCenter)
            self._table.setItem(row, col, item)
        self._set_status(row, status)
        self._set_file_settings(row, source_file, 'Up' if do_up else 'Down', 'Yes' if do_both else 'No', str(avg_steps))
        self._renumber_rows()

    def _add_sample_dialog(self, *, insert_at: int | None = None) -> bool:
        if self._busy():
            return False
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Add queue sample")
        form = QtWidgets.QFormLayout(dialog)
        position = QtWidgets.QLineEdit(str(self.next_cup()))
        name = QtWidgets.QLineEdit()
        sample_set = QtWidgets.QLineEdit()
        treatment = QtWidgets.QLineEdit("NRM")
        source_file = QtWidgets.QLineEdit()
        orientation = QtWidgets.QComboBox()
        orientation.addItems(['Up', 'Down'])
        both_sides = QtWidgets.QCheckBox('Add a Down pass after Up (one step)')
        averages = QtWidgets.QSpinBox()
        averages.setRange(1, 32767)
        form.addRow("Changer position", position)
        form.addRow("Sample name", name)
        form.addRow("Sample set", sample_set)
        form.addRow("Treatment sequence", treatment)
        form.addRow('Index file (optional)', source_file)
        form.addRow('Initial orientation', orientation)
        form.addRow('', both_sides)
        form.addRow('AvgSteps (blocks per treatment)', averages)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        name.setFocus()
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return False
        if not position.text().strip() or not name.text().strip():
            QtWidgets.QMessageBox.warning(
                self,
                "Add queue sample",
                "Changer position and sample name are required.",
            )
            return False
        if not self.make_room(position.text(), name.text().strip(), sample_set.text().strip(), source_file.text().strip()):
            return False
        row = self._table.rowCount() if insert_at is None else int(insert_at)
        self._insert_sample_row(
            row,
            position=position.text().strip(),
            name=name.text().strip(),
            sample_set=sample_set.text().strip(),
            treatment=treatment.text().strip() or "NRM",
            source_file=source_file.text().strip(),
            do_up=orientation.currentText() == 'Up',
            do_both=both_sides.isChecked(),
            avg_steps=averages.value(),
        )
        return True

    def add_sample(
        self,
        *,
        position: str,
        name: str,
        sample_set: str = "",
        treatment: str = "NRM",
        insert_at: int | None = None,
        source_file: str = '',
        do_up: bool = True,
        do_both: bool = False,
        avg_steps: int = 1,
    ) -> int:
        """Add a validated operator-selected specimen and return its row."""

        clean_position = position.strip()
        validate_average_count(avg_steps)
        clean_name = name.strip()
        if type(do_up) is not bool or type(do_both) is not bool:
            raise ValueError('Orientation settings must be explicit booleans.')
        if not clean_position or not clean_name:
            raise ValueError("Changer position and sample name are required.")
        row = self._table.rowCount() if insert_at is None else int(insert_at)
        self._insert_sample_row(
            row,
            position=clean_position,
            name=clean_name,
            sample_set=sample_set.strip(),
            treatment=treatment.strip() or "NRM",
            source_file=source_file.strip(), do_up=do_up, do_both=do_both, avg_steps=avg_steps,
        )
        return max(0, min(row, self._table.rowCount() - 1))

    def check_index_queue_settings(self, source_file: str, treatment: str, *, do_up: bool,
                                   do_both: bool, avg_steps: int) -> None:
        if not source_file:
            return
        source_key = os.path.normcase(os.path.normpath(source_file))
        expected = (parse_queue_sequence(treatment), 'Up' if do_up else 'Down',
                    'Yes' if do_both else 'No', avg_steps)
        for row in self.row_snapshot():
            current = row.get('source_file')
            if (not current or os.path.normcase(os.path.normpath(current)) != source_key
                    or row['status'] in {'Done', 'Skipped', 'Aborted'}):
                continue
            settings = (parse_queue_sequence(row['treatment'] or 'NRM'), row['orientation'] or 'Up',
                        row['both_sides'] or 'No', _parse_avg_steps(row.get('avg_steps', '1')))
            if settings != expected:
                raise ValueError('Queued specimens from this index have different settings. '
                                 'Update the existing queue rows or select matching defaults.')

    def _make_positions_sequential(self) -> bool:
        if self._busy():
            return False
        if self._table.rowCount() == 0:
            QtWidgets.QMessageBox.information(self, "Sequential positions", "The queue is empty.")
            return False
        start, accepted = QtWidgets.QInputDialog.getInt(
            self,
            "Sequential positions",
            "First changer hole",
            1,
            1,
            9999,
        )
        if not accepted:
            return False
        before = self.row_snapshot()
        try:
            self.apply_sequential_positions(start)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "Sequential positions", str(exc))
            return False
        self._undo.append(("Numbered the cups in order", before))
        self._show_undo()
        return True

    def apply_sequential_positions(self, start: int = 1, prefix: str = "A") -> None:
        """Assign deterministic changer positions while preserving queue content."""
        rows, geometry = self._table.rowCount(), self._geometry()
        cups = (range(start, start + rows) if geometry is None
                else [cup for cup in tray_cups(geometry) if cup >= start][:rows])
        if len(cups) < rows:
            raise ValueError(f"Only {plural(len(cups), 'cup')} from cup {start} on, for {plural(rows)}.")
        for row, cup in enumerate(cups):
            self._table.setItem(row, 1, QtWidgets.QTableWidgetItem(f"{prefix}{cup}"))
        self._renumber_rows()

    def _export_queue(self) -> Path | None:
        filename, _selected = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export sample queue",
            "rapid_queue.json",
            "RAPID queue (*.json);;CSV queue (*.csv)",
        )
        if not filename:
            return None
        path = Path(filename)
        try:
            write_queue_file(path, self.row_snapshot())
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.critical(self, "Export sample queue", str(exc))
            return None
        return path

    def _import_queue(self) -> Path | None:
        if self._busy():
            return None
        filename, _selected = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Import sample queue",
            "",
            "RAPID queue (*.json *.csv);;All files (*)",
        )
        if not filename:
            return None
        path = Path(filename)
        try:
            rows = read_queue_file(path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            QtWidgets.QMessageBox.critical(self, "Import sample queue", str(exc))
            return None
        self._edit(f"Opened {path.name}", rows)
        return path

    def _clear_table(self) -> None:
        self._table.setRowCount(0)
        self._update_count()

    def _update_count(self) -> None:
        n = self._table.rowCount()
        self._show_selection()
        self._run_btn.setEnabled(n > 0)
        self._send_btn.setEnabled(n > 0)
        self._clear_btn.setEnabled(n > 0)
        self._changed.start()

    def _context_menu(self, pos: QtCore.QPoint) -> None:
        row = self._table.rowAt(pos.y())
        if row < 0:
            return
        point = self._table.viewport().mapToGlobal(pos)
        chosen = self._selected_rows()
        if len(chosen) > 1 and row in chosen:
            cups = sorted({hole for hole, error in (_parse_hole(self._safe_cell(line, 1)) for line in chosen) if not error})
            menu = self.group_menu(chosen, cups)
            menu.exec(point)
            menu.deleteLater()
            return
        cup, geometry = _parse_hole(self._safe_cell(row, 1))[0], self._geometry()
        if geometry is not None and cup in tray_cups(geometry) and self.rows_in(cup) == [row]:
            self._show_cup_menu([cup], point)
            return
        menu = QtWidgets.QMenu(self)  # no usable cup, or a cup with two samples: act on this line only
        menu.addAction("Delete", lambda: self.delete_row(row)).setEnabled(not self._host.busy())
        menu.addAction("Sample Info", lambda: self._show_sample_info(row))
        for action in self._add_row_actions(menu, row):
            action.setEnabled(not self._host.busy())
        menu.exec(point)
        menu.deleteLater()

    def _selected_rows(self) -> list[int]:
        return sorted(index.row() for index in self._table.selectionModel().selectedRows())

    def delete_row(self, row: int) -> bool:
        return bool(self.delete_rows([row]))

    def _show_sample_info(self, row: int) -> None:
        if not 0 <= row < self._table.rowCount():
            return
        QtWidgets.QMessageBox.information(
            self,
            "Queue sample",
            "\n".join(
                f"{column}: {self._safe_cell(row, index)}"
                for index, column in enumerate(_COLS[1:], start=1)
            ),
        )

    def edit_file_settings(self, row: int) -> bool:
        """Apply orientation settings to every queued row of the selected file."""
        if self._busy() or not 0 <= row < self._table.rowCount():
            return False
        def identity(index):
            source = self._safe_cell(index, 6)
            return ('index', os.path.normcase(str(Path(source).resolve()))) if source else ('manual', self._safe_cell(index, 3) or 'SampleSet')
        key = identity(row)
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle('Queue file settings')
        form = QtWidgets.QFormLayout(dialog)
        description = QtWidgets.QLabel(self._safe_cell(row, 6) or self._safe_cell(row, 3) or 'SampleSet')
        description.setWordWrap(True)
        form.addRow('File', description)
        orientation = QtWidgets.QComboBox(dialog)
        orientation.addItems(['Up', 'Down'])
        orientation.setCurrentText(self._safe_cell(row, 7) or 'Up')
        both = QtWidgets.QCheckBox('Add a Down pass after Up (one step)', dialog)
        both.setChecked(self._safe_cell(row, 8) == 'Yes')
        averages = QtWidgets.QSpinBox(dialog)
        averages.setRange(1, 32767)
        try:
            averages.setValue(_parse_avg_steps(self._safe_cell(row, 9)))
        except ValueError:
            averages.setValue(1)
        form.addRow('Initial orientation', orientation)
        form.addRow('', both)
        form.addRow('AvgSteps (blocks per treatment)', averages)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, dialog)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return False
        self._remember("Changed the file settings")
        for index in range(self._table.rowCount()):
            if identity(index) == key:
                self._set_file_settings(index, self._safe_cell(index, 6), orientation.currentText(), 'Yes' if both.isChecked() else 'No', str(averages.value()))
        return True

    def _on_run_queue(self) -> None:
        rows, errors = _read_queue_rows(self._table)
        validation = validate_queue_samples(rows)
        validation_errors = list(errors) + list(validation.errors)
        if validation_errors:
            QtWidgets.QMessageBox.critical(
                self,
                "Invalid queue",
                "Cannot start queue because:\n\n"
                + "\n".join(f"• {e}" for e in validation_errors),
            )
            return
        if validation.warnings:
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    "Queue validation warnings",
                    "The queue has warnings:\n\n"
                    + "\n".join(f"• {w}" for w in validation.warnings)
                    + "\n\nContinue anyway?",
                    QtWidgets.QMessageBox.StandardButton.Yes
                    | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No,
                )
                != QtWidgets.QMessageBox.StandardButton.Yes
            ):
                return

        owner = self.window()
        options = self._run_options(owner)
        request = getattr(owner, 'request_queue_run', None)
        if callable(request):
            def still_current():
                current, current_errors = _read_queue_rows(self._table)
                return not current_errors and current == rows and self._run_options(owner) == options

            request(rows, options, still_current=still_current)
        elif hasattr(owner, "start_queue_run"):
            owner.start_queue_run(rows, options)
        else:
            QtWidgets.QMessageBox.critical(
                self,
                "Cannot run queue",
                "Window controller missing.",
            )

    def _run_options(self, owner):
        options = _queue_options_from_ui(
            self._order_radios,
            self._reload_radios,
            self._final_radios,
            self._holder_radios,
            samples_between_holder=self._holder_every.value(),
        )
        station = getattr(getattr(owner, 'config', None), 'motor_station', None)
        if station is not None and station.use_xy_table is False:
            options.use_xy_table = False
        return options

    def _on_pause_queue(self) -> None:
        owner = self.window()
        if hasattr(owner, "toggle_queue_pause"):
            owner.toggle_queue_pause()
        elif hasattr(owner, "toggle_measurement_pause"):
            owner.toggle_measurement_pause()
        else:
            QtWidgets.QMessageBox.information(self, "Pause", "No active measurement to pause.")

    def _on_halt_queue(self) -> None:
        owner = self.window()
        if hasattr(owner, "halt_measurement"):
            owner.halt_measurement()
        elif hasattr(owner, "cancel_queue_run"):
            owner.cancel_queue_run("Queue halt requested.")
        else:
            QtWidgets.QMessageBox.information(self, "Halt", "No active run to halt.")

    def _on_rerun_failed(self) -> None:
        if self._busy():
            return
        count = self.rerun_failed_samples()
        if count == 0:
            QtWidgets.QMessageBox.information(self, "Rerun Failed", "No failed samples to rerun.")
            return
        QtWidgets.QMessageBox.information(
            self,
            "Rerun Failed",
            f"{count} sample{'s' if count != 1 else ''} set to Pending.",
        )

    def start_queue_sample(self, sample_name: str) -> None:
        """Set the selected sample to Running state."""
        for row in range(self._table.rowCount()):
            if self._table.item(row, 2).text() == sample_name:
                self._set_status(row, "Running")
                return

    def set_queue_command_status(self, command, status: str) -> bool:
        """Update only the original compiled row, including repeated side passes."""
        for row in range(self._table.rowCount()):
            number = self._table.item(row, 0)
            if command.row_id:
                matches = number is not None and number.data(QtCore.Qt.UserRole) == command.row_id
            else:
                source = self._safe_cell(row, 6)
                identity = os.path.normcase(str(Path(source).resolve())) if source else self._safe_cell(row, 3) or 'SampleSet'
                hole, error = _parse_hole(self._safe_cell(row, 1))
                matches = error is None and hole == command.hole and identity == command.file_id and self._safe_cell(row, 2) == command.sample_name
            if matches:
                if self._undo:
                    self.forget_edits()
                self._set_status(row, status)
                return True
        return False

    def mark_queue_sample_done(self, sample_name: str) -> None:
        """Set the selected sample to Done state."""
        for row in range(self._table.rowCount()):
            if self._table.item(row, 2).text() == sample_name:
                self._set_status(row, "Done")
                return

    def set_queue_sample_failed(self, sample_name: str) -> None:
        """Set the selected sample to Error state."""
        for row in range(self._table.rowCount()):
            if self._table.item(row, 2).text() == sample_name:
                self._set_status(row, "Error")
                return

    def rerun_failed_samples(self) -> int:
        """Reset all Error rows to Pending and return count changed."""
        changed = 0
        for row in range(self._table.rowCount()):
            if self._table.item(row, 5) is None:
                continue
            status = self._table.item(row, 5).text()
            if status == "Error":
                self._set_status(row, "Pending")
                changed += 1
        return changed

    def recover_interrupted_samples(self) -> int:
        """Mark lingering Running rows as Interrupted and return count changed."""
        recovered = 0
        for row in range(self._table.rowCount()):
            if self._table.item(row, 5) is None:
                continue
            status = self._table.item(row, 5).text()
            if status in {"Running", "Up Captured"}:
                self._set_status(row, "Interrupted")
                recovered += 1
        return recovered

    def interrupted_sample_names(self) -> list[str]:
        """Return sample names still waiting for an explicit recovery decision."""
        names: list[str] = []
        for row in range(self._table.rowCount()):
            if self._safe_cell(row, 5) == "Interrupted":
                names.append(self._safe_cell(row, 2))
        return names

    def apply_interrupted_recovery(self, action: str) -> int:
        """Apply a recovery action to all interrupted rows."""
        changed = 0
        for row in range(self._table.rowCount()):
            if self.apply_recovery_to_row(row, action):
                changed += 1
        return changed

    def apply_recovery_to_row(self, row: int, action: str) -> bool:
        """Apply an explicit rerun, skip, or abort choice to one interrupted row."""
        if row < 0 or row >= self._table.rowCount():
            return False
        if self._safe_cell(row, 5) != "Interrupted":
            return False
        self._set_status(row, _status_for_recovery_action(action))
        return True

    def skip_selected_sample(self, sample_name: str) -> None:
        """Set the selected sample to Skipped."""
        for row in range(self._table.rowCount()):
            if self._table.item(row, 2).text() == sample_name:
                self._set_status(row, "Skipped")
                return

    def row_snapshot(self) -> list[dict[str, str]]:
        """Serialize the queue table for persistence."""
        rows: list[dict[str, str]] = []
        for row in range(self._table.rowCount()):
            rows.append({
                "position": self._safe_cell(row, 1),
                "sample_name": self._safe_cell(row, 2),
                "sample_set": self._safe_cell(row, 3),
                "treatment": self._safe_cell(row, 4),
                "status": self._safe_cell(row, 5),
            })
            source_file, orientation, both_sides = (self._safe_cell(row, column) for column in (6, 7, 8))
            if source_file or orientation not in {'', 'Up'} or both_sides not in {'', 'No'}:
                rows[-1].update(source_file=source_file, orientation=orientation, both_sides=both_sides)
            averages = self._safe_cell(row, 9)
            if averages != '1':
                rows[-1]['avg_steps'] = averages
            number = self._table.item(row, 0)
            if number is not None and number.data(QtCore.Qt.UserRole):
                rows[-1]['row_id'] = number.data(QtCore.Qt.UserRole)
        return rows

    def load_rows(self, rows: list[dict[str, str]]) -> None:
        """Load queue table rows from persisted data."""
        if not rows:
            self._clear_table()
            return
        self._table.setRowCount(0)
        for row in rows:
            num = self._safe_cell_from_map(row, "position", "")
            sample_name = self._safe_cell_from_map(row, "sample_name", "")
            sample_set = self._safe_cell_from_map(row, "sample_set", "")
            treatment = self._safe_cell_from_map(row, "treatment", "")
            status = self._safe_cell_from_map(row, "status", "Pending")
            self._append_row(
                num,
                sample_name,
                sample_set,
                treatment,
                status,
            )
            self._set_file_settings(self._table.rowCount() - 1,
                self._safe_cell_from_map(row, 'source_file', ''),
                self._safe_cell_from_map(row, 'orientation', 'Up') or 'Up',
                self._safe_cell_from_map(row, 'both_sides', 'No') or 'No',
                self._safe_cell_from_map(row, 'avg_steps', '1'))
            if row.get('row_id'):
                self._table.item(self._table.rowCount() - 1, 0).setData(QtCore.Qt.UserRole, row['row_id'])
        self._renumber_rows()

    def _append_row(
        self,
        pos: str,
        name: str,
        sample_set: str,
        treatment: str,
        status: str,
    ) -> None:
        self._add_sample_row(
            0,
            pos,
            name,
            sample_set,
            treatment,
            _normalize_status(status),
        )

    def _renumber_rows(self) -> None:
        for row in range(self._table.rowCount()):
            if self._table.item(row, 0) is not None:
                self._table.item(row, 0).setText(str(row + 1))

    def _safe_cell_from_map(self, row: dict[str, str], key: str, default: str) -> str:
        value = row.get(key, default)
        return str(value) if value is not None else default

    def _safe_cell(self, row: int, col: int) -> str:
        item = self._table.item(row, col)
        if item is None:
            return ""
        return item.text().strip()

    def _set_status(self, row: int, status: str) -> None:
        item = self._table.item(row, 5)
        if item is None:
            return
        normalized = _normalize_status(status)
        item.setText(normalized)
        if normalized == "Pending":
            item.setForeground(QtGui.QBrush(QtCore.Qt.GlobalColor.darkGray))
        elif normalized == "Running":
            item.setForeground(
                QtGui.QBrush(QtCore.Qt.GlobalColor.darkGreen)
            )
        elif normalized == "Done":
            item.setForeground(
                QtGui.QBrush(QtCore.Qt.GlobalColor.darkGreen)
            )
        elif normalized == "Error":
            item.setForeground(
                QtGui.QBrush(QtCore.Qt.GlobalColor.red)
            )
        elif normalized == "Skipped":
            item.setForeground(
                QtGui.QBrush(QtCore.Qt.GlobalColor.darkYellow)
            )
        elif normalized in {"Interrupted", "Up Captured"}:
            item.setForeground(
                QtGui.QBrush(QtGui.QColor("#b45309"))
            )
        elif normalized == "Rerun":
            item.setForeground(
                QtGui.QBrush(QtGui.QColor("#7c3aed"))
            )
        elif normalized == "Aborted":
            item.setForeground(
                QtGui.QBrush(QtCore.Qt.GlobalColor.red)
            )
        else:
            item.setForeground(QtGui.QBrush(QtCore.Qt.GlobalColor.black))

    def _print_queue(self) -> bool:
        return print_widget_snapshot(
            self,
            self._list_views.currentWidget(),
            title="RAPID sample queue",
        )


def write_queue_file(path: Path | str, rows: list[dict[str, str]]) -> Path:
    """Write a portable queue document using an atomic same-directory replace."""

    destination = Path(path)
    if destination.suffix.lower() not in {".json", ".csv"}:
        destination = destination.with_suffix(".json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    fields = ("position", "sample_name", "sample_set", "treatment", "status", "source_file", "orientation", "both_sides", "row_id", "avg_steps")
    try:
        if destination.suffix.lower() == ".csv":
            with temporary.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for row in rows:
                    writer.writerow({field: str(row.get(field, '1' if field == 'avg_steps' else "")) for field in fields})
        else:
            temporary.write_text(
                json.dumps(
                    {"schema": _QUEUE_FILE_SCHEMA, "rows": rows},
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        os.replace(temporary, destination)
    finally:
        if temporary.exists():
            temporary.unlink()
    return destination


def read_queue_file(path: Path | str) -> list[dict[str, str]]:
    """Read and validate JSON/CSV queue rows without mutating the active table."""

    source = Path(path)
    fields = ("position", "sample_name", "sample_set", "treatment", "status")
    if source.suffix.lower() == ".csv":
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            raw_rows: object = list(csv.DictReader(handle))
    else:
        payload = json.loads(source.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or payload.get("schema") != _QUEUE_FILE_SCHEMA:
            raise ValueError(f"Unsupported queue file schema in {source.name}.")
        raw_rows = payload.get("rows")
    if not isinstance(raw_rows, list):
        raise ValueError(f"Queue file {source.name} does not contain a row list.")

    rows: list[dict[str, str]] = []
    for index, raw in enumerate(raw_rows, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"Queue row {index} is not an object.")
        row = {field: str(raw.get(field, "") or "").strip() for field in fields}
        if not row["position"] or not row["sample_name"]:
            raise ValueError(f"Queue row {index} requires position and sample_name.")
        row["treatment"] = row["treatment"] or "NRM"
        row["status"] = _normalize_status(row["status"])
        for field in ('source_file', 'orientation', 'both_sides', 'row_id'):
            value = str(raw.get(field, '') or '').strip()
            if value:
                row[field] = value
        if 'avg_steps' in raw:
            averages = _parse_avg_steps(raw['avg_steps'])
            if averages != 1:
                row['avg_steps'] = str(averages)
        rows.append(row)
    return rows


def _parse_avg_steps(value: object) -> int:
    if type(value) is int:
        return validate_average_count(value)
    if not isinstance(value, str) or not re.fullmatch(r'[1-9]\d*', value.strip()):
        raise ValueError('AvgSteps must be an integer from 1 to 32767.')
    return validate_average_count(int(value.strip()))


def _parse_hole(position_text: str) -> tuple[int | None, str | None]:
    if not position_text:
        return None, "position is empty"
    match = re.search(r"(\d+)", position_text.strip())
    if not match:
        return None, f"position '{position_text}' does not contain a valid hole index"
    try:
        hole = int(match.group(1))
    except ValueError:
        return None, f"position '{position_text}' could not be parsed"
    if hole < 1:
        return None, f"position '{position_text}' must be >= 1"
    return hole, None


def _parse_step_count(treatment_text: str) -> int:
    if not treatment_text:
        return 1
    return len(re.split(r'→|->', treatment_text))


def _normalize_status(status: str) -> str:
    status = (status or "Pending").strip().title()
    if status == "Resume":
        return "Interrupted"  # Older saves used Resume for a fresh acquisition.
    if status in {"Pending", "Running", "Up Captured", "Done", "Error", "Skipped", "Interrupted", "Rerun", "Aborted"}:
        return status
    if status in {"Queued", "Queued (Ready)"}:
        return "Pending"
    if status in {"Running...", "Running (Queued)"}:
        return "Running"
    return "Pending"


def _status_for_recovery_action(action: str) -> str:
    normalized = (action or "").strip().lower().replace("-", "").replace("_", "")
    if normalized in {"rerun", "replay"}:
        return "Rerun"
    if normalized == "skip":
        return "Skipped"
    if normalized == "abort":
        return "Aborted"
    raise ValueError(f"Unknown interrupted recovery action '{action}'.")


def _read_queue_rows(table: QtWidgets.QTableWidget) -> tuple[list[QueueSample], list[str]]:
    samples: list[QueueSample] = []
    errors: list[str] = []

    for row in range(table.rowCount()):
        def _cell(i: int) -> str:
            item = table.item(row, i)
            return item.text().strip() if item is not None else ""

        row_no = row + 1
        status = _cell(5)
        if status in {"Done", "Skipped", "Aborted"}:
            continue
        if status in {"Interrupted", "Up Captured", "Resume"}:
            errors.append(
                f"row {row_no}: interrupted sample requires Re-run, Skip, or Abort before queue start"
            )
            continue

        position = _cell(1)
        sample_name = _cell(2)
        sample_set = _cell(3) or "SampleSet"
        treatment = _cell(4)
        source_file, orientation, both_sides = _cell(6), _cell(7) or 'Up', _cell(8) or 'No'
        try:
            averages = _parse_avg_steps(_cell(9) if table.columnCount() > 9 else '1')
        except ValueError as exc:
            errors.append(f'row {row_no}: {exc}')
            continue
        if orientation not in {'Up', 'Down'} or both_sides not in {'Yes', 'No'}:
            errors.append(f'row {row_no}: orientation must be Up/Down and Both Sides must be Yes/No')
            continue
        if source_file:
            if not Path(source_file).is_absolute():
                errors.append(f'row {row_no}: index file must be an absolute path')
                continue
            source_file = os.path.normpath(source_file)
            file_id = os.path.normcase(source_file)
        else:
            file_id = sample_set

        hole, hole_error = _parse_hole(position)
        if hole_error is not None:
            errors.append(f"row {row_no}: {hole_error}")
            continue

        if not sample_name:
            # defer to queue validator for consistent formatting
            sample_name = ""

        try:
            labels = parse_queue_sequence(treatment or 'NRM')
        except ValueError:
            errors.append(f'row {row_no}: treatment sequence contains an empty step')
            continue
        number = table.item(row, 0)
        row_id = number.data(QtCore.Qt.UserRole) if number is not None else None
        if not row_id:
            row_id = uuid.uuid4().hex
            if number is not None: number.setData(QtCore.Qt.UserRole, row_id)
        samples.append(
            QueueSample(
                sample_name=sample_name,
                file_id=file_id,
                hole=hole,
                do_up=orientation == 'Up',
                do_both=both_sides == 'Yes',
                measurement_step_count=_parse_step_count(treatment),
                measurement_labels=labels,
                source_file=source_file,
                row_id=row_id,
                avg_steps=averages,
            )
        )

    return samples, errors


def _queue_options_from_ui(
    order_radios: list[QtWidgets.QRadioButton],
    reload_radios: list[QtWidgets.QRadioButton],
    final_radios: list[QtWidgets.QRadioButton],
    holder_radios: list[QtWidgets.QRadioButton],
    samples_between_holder: int = QueueOptions.samples_between_holder,
) -> QueueOptions:
    return QueueOptions(
        ascending=order_radios[0].isChecked(),
        load_return=reload_radios[0].isChecked(),
        do_return=final_radios[0].isChecked(),
        repeat_holder=holder_radios[0].isChecked(),
        samples_between_holder=samples_between_holder,
    )
