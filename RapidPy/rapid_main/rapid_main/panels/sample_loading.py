"""Load SAM files the way VB6's Sample Index Registry did: pick a file, choose the step, add it to the registry."""
from __future__ import annotations

from csv import Error as CsvError
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.data_model import SampleIndexRegistrations
from rapid_main.glass_theme import set_semantic_status
from rapid_main.io.sample_index import find_sample_codes, read_checked_sample_index, read_sample_site
from rapid_main.queue_compiler import parse_queue_sequence
from rapid_main.sample_index_registry import (
    IndexQueueDefaults, clear_registered_indexes, read_registered_indexes, remove_registered_index,
    save_registered_index,
)
from rapidpy_common.flow_layout import FlowLayout

_LAST_FOLDER = "sample-loading/folder"
STEP_TYPES = ("NRM", "AF", "TT", "MW", "Rockmag", "Other")
_SEQUENCE_TYPES = {"AF", "Rockmag"}  # their levels come from the Sequence page, as from VB6's Set Levels
_UNITS = {"TT": " °C", "MW": ""}
_MAX_LABEL = 12


@dataclass
class LoadingHost:
    """What the loading pages need from the main window. The defaults work without one."""
    settings: QtCore.QSettings | None = None
    data_dir: Callable[[], str] = lambda: ""
    backup_dir: Callable[[], str] = lambda: ""
    sequence: Callable[[], tuple[str, ...]] = lambda: ()
    edit_sequence: Callable[[], None] = lambda: None
    geometry: Callable[[], object] | None = None
    simulated: Callable[[], bool] = lambda: True
    busy: Callable[[], bool] = lambda: False
    place: Callable[..., int] | None = None
    message: Callable[[str], None] = lambda _text: None
    log_folder: Callable[[], Path] | None = None


@dataclass(frozen=True)
class LoadedFile:
    path: Path
    registrations: SampleIndexRegistrations
    defaults: IndexQueueDefaults


def section_title(text: str) -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setStyleSheet("font-size: 15px; font-weight: 700; color: #2b2326; background: transparent;")
    return label


def caption(text: str = "") -> QtWidgets.QLabel:
    label = QtWidgets.QLabel(text)
    label.setStyleSheet("font-size: 12px; color: #5F5154; background: transparent;")
    return label


def style_table(table: QtWidgets.QTableWidget) -> None:
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setTextElideMode(QtCore.Qt.TextElideMode.ElideLeft)  # the end of a path names the file
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(30)
    table.horizontalHeader().setHighlightSections(False)
    table.horizontalHeader().setDefaultAlignment(
        QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
    table.setStyleSheet(
        "QTableWidget { border: 1px solid rgba(122,2,25,0.14); border-radius: 10px;"
        " alternate-background-color: rgba(122,2,25,0.035);"
        " selection-background-color: rgba(122,2,25,0.13); selection-color: #2b2326; }"
        "QTableWidget::item { padding: 2px 6px; }"
        "QTableWidget::item:selected { background: rgba(122,2,25,0.13); color: #2b2326; }")


def describe_directions(defaults: IndexQueueDefaults) -> str:
    return {(True, True): "Up, then down", (True, False): "Up", (False, False): "Down",
            (False, True): "Down, up already measured"}[defaults.do_up, defaults.do_both]


def short_steps(treatment: str) -> str:
    labels = parse_queue_sequence(treatment)
    return " → ".join(labels) if len(labels) <= 2 else f"{labels[0]} … {labels[-1]} ({len(labels)} steps)"


def _only_af(labels) -> bool:
    return all(re.match(r"(AF|NRM$)", label, re.IGNORECASE) for label in labels)


def step_type(labels: tuple[str, ...]) -> tuple[str, str]:
    """Return VB6's step type, with its level or label, for saved treatment labels."""
    if len(labels) > 1:
        return ("AF" if _only_af(labels) else "Rockmag"), ""
    label = labels[0]
    if label.upper() == "NRM":
        return "NRM", ""
    match = re.fullmatch(r"(TT|MW)\s*(\d+(?:\.\d+)?)", label, re.IGNORECASE)
    if match:
        return match[1].upper(), match[2]
    if _only_af(labels):
        return "AF", ""
    return ("Rockmag" if re.match(r"(ARM|IRM|RRM|SUSC)", label, re.IGNORECASE) else "Other"), label


def next_position(geometry, occupied, *, ascending: bool) -> int | None:
    """VB6's "position of first sample": the cup after the last one in use, or ``None`` when full."""
    cups = [slot for slot in range(geometry.slot_min, geometry.slot_max + 1) if not geometry.is_empty(slot)]
    used = set(occupied).intersection(cups)
    if ascending:
        return next((slot for slot in cups if not used or slot > max(used)), None)
    return next((slot for slot in reversed(cups) if not used or slot < min(used)), None)


class SamFilePage(QtWidgets.QWidget):
    """Page 1: the SAM file form beside the registry of files ready for the changer."""

    registry_changed = QtCore.Signal()
    continue_requested = QtCore.Signal()
    clear_requested = QtCore.Signal()
    file_registered = QtCore.Signal(object)

    def __init__(self, host: LoadingHost, parent=None) -> None:
        super().__init__(parent)
        self._host = host
        self._file: Path | None = None
        self._registrations: SampleIndexRegistrations | None = None
        self._registered: dict[Path, IndexQueueDefaults] = {}
        self._memory: dict[Path, IndexQueueDefaults] = {}  # used when no operator settings are available
        self._counts: dict[Path, tuple[int, tuple[str, ...]]] = {}
        self.may_remove: Callable[[list[Path]], bool] = lambda _paths: True
        self._saved_steps: tuple[str, ...] | None = None
        self._columns = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.LeftToRight, self)
        self._columns.setContentsMargins(0, 0, 0, 0)
        self._columns.setSpacing(12)
        self._columns.addWidget(self._build_form(), 5)
        self._columns.addWidget(self._build_registry(), 6)
        self._show_file(None)
        self._select_type("NRM")

    # Form ----------------------------------------------------------------------
    def _build_form(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        column = QtWidgets.QVBoxLayout(card)
        column.setContentsMargins(18, 14, 18, 16)
        column.setSpacing(9)
        column.addWidget(section_title("Load SAM file"))

        # One label column for the whole form: the file above the line, how to measure it below.
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(9)
        grid.setColumnStretch(1, 1)
        self.folder_edit = QtWidgets.QLineEdit()
        self.folder_edit.setAccessibleName("Data folder")
        self.folder_edit.editingFinished.connect(self._folder_typed)
        browse = QtWidgets.QPushButton("Browse…")
        browse.setToolTip("Choose a .sam file. The other sample codes beside it are listed too.")
        browse.clicked.connect(self._browse_file)
        grid.addWidget(caption("Data folder"), 0, 0)
        grid.addWidget(self.folder_edit, 0, 1)
        grid.addWidget(browse, 0, 2)
        self.code_box = QtWidgets.QComboBox()
        self.code_box.setAccessibleName("Sample code")
        self.code_box.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.code_box.setMinimumContentsLength(12)
        self.code_box.activated.connect(lambda index: self.open_file(self.code_box.itemData(index)))
        grid.addWidget(caption("Sample code"), 1, 0)
        grid.addWidget(self.code_box, 1, 1, 1, 2)

        self.info = QtWidgets.QLabel()
        self.info.setAccessibleName("File info")
        self.info.setWordWrap(True)
        self.info.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.info.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info.setStyleSheet("background: rgba(122,2,25,0.045); border: 1px solid rgba(122,2,25,0.12);"
                                " border-radius: 9px; padding: 7px 10px; font-size: 12px; color: #2b2326;")
        grid.addWidget(self.info, 2, 1, 1, 2)
        line = QtWidgets.QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: rgba(122,2,25,0.14); border: none;")
        grid.addWidget(line, 3, 0, 1, 3)

        pills = QtWidgets.QWidget()
        flow = FlowLayout(pills, margin=0, h_spacing=5, v_spacing=5)
        self.types = QtWidgets.QButtonGroup(self)
        self.type_buttons: dict[str, QtWidgets.QPushButton] = {}
        for name in STEP_TYPES:
            button = QtWidgets.QPushButton(name)
            button.setCheckable(True)
            button.setStyleSheet(
                "QPushButton { padding: 5px 13px; border-radius: 14px; min-height: 18px; }"
                "QPushButton:checked { background: #7A0219; color: white; border: 1px solid #4C0010; }"
                "QPushButton:focus { border: 2px solid #C98A00; }")
            self.types.addButton(button)
            self.type_buttons[name] = button
            flow.addWidget(button)
        self.types.buttonClicked.connect(self._type_clicked)
        step = caption("Demag step")
        step.setToolTip("Type of demagnetization step")
        step.setMinimumHeight(30)  # in line with the first row of types
        grid.addWidget(step, 4, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        grid.addWidget(pills, 4, 1, 1, 2)
        grid.addWidget(self._build_levels(), 5, 1, 1, 2)

        directions = QtWidgets.QWidget()
        flow = FlowLayout(directions, margin=0, h_spacing=18, v_spacing=4)
        self.up, self.down = QtWidgets.QCheckBox("Up"), QtWidgets.QCheckBox("Down")
        self.already_up = QtWidgets.QCheckBox("Up already measured")
        self.up.setChecked(True)
        self.down.setChecked(True)
        for box in (self.up, self.down, self.already_up):
            flow.addWidget(box)
        self.up.toggled.connect(self._up_changed)
        self.already_up.toggled.connect(self._already_up_changed)
        self.down.toggled.connect(self._update_summary)
        grid.addWidget(caption("Directions"), 6, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        grid.addWidget(directions, 6, 1, 1, 2)

        self.blocks = QtWidgets.QSpinBox()
        self.blocks.setAccessibleName("Measurement blocks per cycle")
        self.blocks.setRange(1, 32767)
        self.blocks.setMinimumWidth(80)
        self.blocks.valueChanged.connect(self._update_summary)
        self.blocks.setToolTip("Measurement blocks per cycle")
        self.blocks.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed)
        grid.addWidget(caption("Blocks per cycle"), 7, 0)
        grid.addWidget(self.blocks, 7, 1)
        self.susceptibility = QtWidgets.QCheckBox("Measure susceptibility")
        self.susceptibility.setToolTip("Adds a susceptibility step after the chosen step, for one direction.")
        self.susceptibility.toggled.connect(self._update_summary)
        grid.addWidget(self.susceptibility, 8, 1, 1, 2)
        column.addLayout(grid)

        self.status = QtWidgets.QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        column.addWidget(self.status)
        actions = QtWidgets.QHBoxLayout()
        self.add_button = QtWidgets.QPushButton("Add to registry")
        self.add_button.setObjectName("accent")
        self.add_button.setMinimumHeight(36)
        self.add_button.clicked.connect(self.add_to_registry)
        self.view_button = QtWidgets.QPushButton("Open SAM file")
        self.view_button.setMinimumHeight(36)
        self.view_button.setToolTip("Show the file in the program Windows uses for it.")
        self.view_button.clicked.connect(self._view_file)
        actions.addWidget(self.add_button, 2)
        actions.addWidget(self.view_button, 1)
        column.addLayout(actions)
        column.addStretch(1)
        return card

    def _build_levels(self) -> QtWidgets.QStackedWidget:
        """One line under the step types: a note, a level, the sequence, or a free label."""
        self._level_stack = QtWidgets.QStackedWidget()
        self._level_stack.setFixedHeight(36)

        def page(*widgets, stretch: int = -1) -> None:
            holder = QtWidgets.QWidget()
            row = QtWidgets.QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            for index, widget in enumerate(widgets):
                row.addWidget(widget, int(index == stretch))
            if stretch < 0:
                row.addStretch(1)
            self._level_stack.addWidget(holder)

        page(caption("Natural remanence, no treatment."))
        self._level_caption = caption("Level")
        self.level = QtWidgets.QDoubleSpinBox()
        self.level.setAccessibleName("Demagnetization level")
        self.level.setRange(0, 9999)
        self.level.setDecimals(0)
        self.level.setMinimumWidth(110)
        self.level.valueChanged.connect(self._update_summary)
        page(self._level_caption, self.level)
        self.levels_button = QtWidgets.QPushButton("Set levels…")
        self.levels_button.setToolTip("Opens the Sequence page. The levels you generate there appear here.")
        self.levels_button.clicked.connect(self._edit_levels)
        self.steps_label = caption()
        self.steps_label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        page(self.levels_button, self.steps_label, stretch=1)
        self.other = QtWidgets.QLineEdit()
        self.other.setAccessibleName("Other step label")
        self.other.setPlaceholderText("For example ZF1")
        self.other.setMaxLength(_MAX_LABEL)
        self.other.textChanged.connect(self._update_summary)
        page(caption("Label"), self.other, stretch=1)
        return self._level_stack

    # Registry --------------------------------------------------------------------
    def _build_registry(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        column = QtWidgets.QVBoxLayout(card)
        column.setContentsMargins(18, 14, 18, 16)
        column.setSpacing(9)
        column.addWidget(section_title("SAM file registry"))
        note = caption("Files ready for the changer. Click one to change its settings.")
        note.setWordWrap(True)
        column.addWidget(note)
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setAccessibleName("SAM file registry")
        self.table.setHorizontalHeaderLabels(["Sample set", "Step", "Directions", "Blocks", "Samples", "File"])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        style_table(self.table)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        self.table.setMinimumHeight(150)
        self.table.cellClicked.connect(self._row_clicked)
        delete = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.Delete, self.table)
        delete.setContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
        delete.activated.connect(self.remove_selected)
        self.table.itemSelectionChanged.connect(self._update_actions)
        column.addWidget(self.table, 1)
        actions = QtWidgets.QHBoxLayout()
        self.remove_button = QtWidgets.QPushButton("Remove")
        self.remove_button.clicked.connect(self.remove_selected)
        self.clear_button = QtWidgets.QPushButton("Clear registry")
        self.clear_button.clicked.connect(self.clear_requested.emit)
        self.next_button = QtWidgets.QPushButton("Next: Changer List")
        self.next_button.setObjectName("accent")
        self.next_button.setMinimumHeight(36)
        self.next_button.clicked.connect(self.continue_requested.emit)
        actions.addWidget(self.remove_button)
        actions.addWidget(self.clear_button)
        actions.addStretch(1)
        actions.addWidget(self.next_button)
        column.addLayout(actions)
        return card

    def set_columns(self, direction: QtWidgets.QBoxLayout.Direction) -> None:
        """Stand the two cards side by side, or stack them in a narrow tile."""
        self._columns.setDirection(direction)

    # Finding the file ------------------------------------------------------------
    def start(self) -> None:
        """Open the last data folder, once the page is first needed."""
        if self.folder_edit.text() or self._file is not None:
            return
        folder = ""
        if self._host.settings is not None:
            folder = self._host.settings.value(_LAST_FOLDER, "", type=str)
        self.set_folder(folder if folder and Path(folder).is_dir() else self._host.data_dir())

    def set_folder(self, folder: str | Path, select: Path | None = None) -> None:
        """List the sample codes below ``folder`` and open ``select``, or the first as VB6 did."""
        text = str(folder).strip()
        self.folder_edit.setText(text)
        self.folder_edit.setToolTip(text)
        self.code_box.clear()
        self._show_file(None)
        if not text:
            self._say("Select Browse and choose a .sam file.", "neutral")
            return
        try:
            codes = find_sample_codes(text)
        except OSError as exc:
            self._say(f"Couldn't open this folder: {exc.strerror or exc}", "error")
            if select is not None:  # the chosen file may be readable even when its neighbours are not
                self.open_file(select)
            return
        for path in codes:
            self._list_code(path)
        if not codes:
            self._say("No .sam files here or in the folders directly below. "
                      "Use Browse to choose one from anywhere else.", "warning")
            if select is not None:
                self.open_file(select)
            return
        if self._host.settings is not None:
            self._host.settings.setValue(_LAST_FOLDER, text)
        self.open_file(codes[0] if select is None else select)

    def _list_code(self, path: Path) -> None:
        """Name the folder too when it differs from the file's name."""
        same = path.stem.casefold() == path.parent.name.casefold()
        self.code_box.addItem(path.stem if same else f"{path.stem}  (in {path.parent.name or path.parent})", str(path))

    def _folder_typed(self) -> None:
        if self.folder_edit.text().strip() != self.folder_edit.toolTip():
            self.set_folder(self.folder_edit.text())

    def _browse_file(self) -> None:
        """Choose the file itself. As in VB6, ``X\\X.sam`` puts the folder above ``X`` in the form."""
        chosen, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Open sample description file", self.folder_edit.text(),
            "Sample description files (*.sam);;CSV sample lists (*.csv);;All files (*)")
        if chosen:
            path = Path(chosen)
            own_folder = path.stem.casefold() == path.parent.name.casefold()
            self.set_folder(path.parent.parent if own_folder else path.parent, select=path)

    def open_file(self, path: str | Path) -> bool:
        """Read ``path`` and show its details. Settings already in the registry are restored."""
        try:
            path = Path(path).resolve(strict=True)
            registrations = read_checked_sample_index(path)
            site = read_sample_site(path)
        except (OSError, RuntimeError, ValueError, CsvError) as exc:
            self._show_file(None)
            self._say(f"Couldn't load {Path(path).name}: {exc}", "error")
            return False
        index = next((row for row in range(self.code_box.count())
                      if Path(self.code_box.itemData(row)).resolve() == path), -1)
        if index < 0:
            self._list_code(path)
            index = self.code_box.count() - 1
        self.code_box.setCurrentIndex(index)
        self._show_file(path, registrations, site)
        row = next((row for row in range(self.table.rowCount()) if self._path_at(row) == path), -1)
        if row >= 0:
            self.table.selectRow(row)
        else:
            self.table.clearSelection()
        saved = self._registered.get(path)
        if saved is not None:
            self._apply(saved)
        else:
            self._saved_steps = None
            self._show_steps()
            self._update_summary()
        return True

    def _show_file(self, path, registrations=None, site=None) -> None:
        self._file, self._registrations = path, registrations
        if path is None:
            self.info.setText("No file loaded")
            self.info.setToolTip("")
        else:
            names = registrations.names
            line = f"{len(names)} sample{'s' if len(names) != 1 else ''}: {names[0]}"
            if len(names) > 1:
                line += f" to {names[-1]}"
            place = "     ".join(f"{label} {value}" for label, value in (
                ("Latitude", site.latitude), ("Longitude", site.longitude), ("Mag. dec.", site.declination)) if value)
            backup = self._host.backup_dir().strip()
            self.info.setText("\n".join(filter(None, (
                site.locality, line, place, f"Backup folder: {backup}" if backup else "No backup folder is set"))))
            self.info.setToolTip(str(path))
        self._update_actions()

    def _view_file(self) -> None:
        if self._file is not None and not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self._file))):
            self._say(f"Windows has no program set to open {self._file.name}.", "warning")

    # Step, directions and blocks ---------------------------------------------------
    def refresh_mode(self) -> None:
        """Offer only the steps this mode can measure."""
        simulated = self._host.simulated()
        self.type_buttons["TT"].setToolTip(
            "Heat the samples and let them cool before loading them. RAPID only measures them.")
        for name in ("MW", "Other"):
            self.type_buttons[name].setEnabled(simulated)
            self.type_buttons[name].setToolTip(
                "" if simulated else "RAPID can't measure this step with the real instrument yet. It works in No-Comm.")
        if not simulated and self.current_type() in {"MW", "Other"}:
            self._select_type("NRM")

    def current_type(self) -> str:
        button = self.types.checkedButton()
        return "NRM" if button is None else button.text()

    def _type_clicked(self, _button=None) -> None:
        self._saved_steps = None
        self._one_direction()
        self._select_type(self.current_type())

    def _one_direction(self) -> None:
        """A sequence of steps runs in one direction, so drop Down while Up is chosen, as VB6 did."""
        if self.current_type() in _SEQUENCE_TYPES and len(self._steps()) > 1 and self.up.isChecked():
            self.down.setChecked(False)

    def _select_type(self, name: str) -> None:
        self.type_buttons[name].setChecked(True)
        page = 1
        if name == "NRM":
            page = 0
        elif name in _SEQUENCE_TYPES:
            page = 2
            self._show_steps()
        elif name == "Other":
            page = 3
        else:
            self._level_caption.setText("Temperature" if name == "TT" else "Level")
            self.level.setSuffix(_UNITS[name])
        self._level_stack.setCurrentIndex(page)
        self._update_summary()

    def _up_changed(self, on: bool) -> None:
        # As in VB6, measuring up and "up already measured" exclude each other.
        if on:
            self.already_up.setChecked(False)
        self._update_summary()

    def _already_up_changed(self, on: bool) -> None:
        if on:
            self.up.setChecked(False)
            self.down.setChecked(True)
        self._update_summary()

    def _edit_levels(self) -> None:
        self._saved_steps = None
        self._host.edit_sequence()

    def sequence_changed(self) -> None:
        """The Sequence page produced a new set of levels."""
        if self._saved_steps is None:
            self._one_direction()
        self._show_steps()
        self._update_summary()

    def _steps(self) -> tuple[str, ...]:
        return self._saved_steps if self._saved_steps is not None else tuple(self._host.sequence())

    def _show_steps(self) -> None:
        steps = self._steps()
        text = " → ".join(steps)
        self.steps_label.setToolTip(text)
        self.steps_label.setText(short_steps(text) if steps else "No levels yet")

    def form_settings(self) -> IndexQueueDefaults:
        """Return the form's settings, or raise ``ValueError`` naming what is missing."""
        kind = self.current_type()
        if kind == "NRM":
            labels = ("NRM",)
        elif kind in _SEQUENCE_TYPES:
            labels = self._steps()
            if not labels:
                raise ValueError("Set the levels first.")
            if kind == "AF" and not _only_af(labels):
                raise ValueError("The sequence has steps other than AF. Choose Rockmag, or set AF levels.")
        elif kind == "Other":
            label = self.other.text().strip()
            if not label or "→" in label or "->" in label:
                raise ValueError("Type a label for the step.")
            labels = (label,)
        elif kind == "TT" and not self.level.value():
            raise ValueError("Enter the temperature the samples were heated to.")
        else:
            labels = (f"{kind}{self.level.value():g}",)
        if self.susceptibility.isChecked() and "SUSC" not in labels:
            labels = (*labels, "SUSC")
        if not self.up.isChecked() and not self.down.isChecked():
            raise ValueError("Choose a measurement direction.")
        both = self.already_up.isChecked() or (self.up.isChecked() and self.down.isChecked())
        if both and len(labels) > 1:
            raise ValueError("Several steps run in one direction only. Choose Up or Down.")
        return IndexQueueDefaults(" → ".join(labels), self.up.isChecked(), both, self.blocks.value())

    def _apply(self, defaults: IndexQueueDefaults) -> None:
        """Put saved settings back in the form."""
        labels = parse_queue_sequence(defaults.treatment.strip() or "NRM")
        susceptibility = len(labels) > 1 and labels[-1].upper() == "SUSC"
        if susceptibility:
            labels = labels[:-1]
        kind, level = step_type(labels)
        self._saved_steps = labels if kind in _SEQUENCE_TYPES else None
        if kind in _UNITS:
            self.level.setValue(float(level))
        elif kind == "Other":
            self.other.setText(level)
        self.susceptibility.setChecked(susceptibility)
        self.already_up.setChecked(False)
        self.up.setChecked(defaults.do_up)
        self.down.setChecked(defaults.do_both or not defaults.do_up)
        self.already_up.setChecked(defaults.do_both and not defaults.do_up)
        self.blocks.setValue(defaults.avg_steps)
        self._select_type(kind)

    def _say(self, text: str, level: str) -> None:
        set_semantic_status(self.status, text, level, accessible_name="SAM file status", show_prefix=False)
        color = {"warning": "#8A5A00", "error": "#B91C1C", "ready": "#0F766E"}.get(level, "#2b2326")
        self.status.setStyleSheet(f"color: {color}; font-weight: 600; background: transparent;")

    def _update_summary(self, *_args) -> None:
        self._update_actions()
        if self._file is None:
            return
        saved = self._registered.get(self._file)
        self.add_button.setText("Add to registry" if saved is None else "Update registry")
        try:
            defaults = self.form_settings()
        except ValueError as exc:
            self._say(str(exc), "warning")
            self.add_button.setEnabled(False)
            return
        blocks = f"{defaults.avg_steps} block{'s' if defaults.avg_steps != 1 else ''}"
        text = f"{self._file.stem}: {short_steps(defaults.treatment)}, {describe_directions(defaults).lower()}, {blocks}."
        if saved == defaults:
            self._say(f"{text} In the registry.", "ready")
        else:
            self._say(text, "neutral")
        self.add_button.setEnabled(saved != defaults)

    def _update_actions(self) -> None:
        self.add_button.setEnabled(self._file is not None)
        self.view_button.setEnabled(self._file is not None)
        self.remove_button.setEnabled(bool(self.table.selectionModel().selectedRows()))
        self.clear_button.setEnabled(bool(self._registered))
        self.next_button.setEnabled(bool(self._registered))

    # Registry actions ----------------------------------------------------------------
    def add_to_registry(self) -> bool:
        if self._file is None or self._locked():
            return False
        try:
            defaults = self.form_settings()
            if self._host.settings is None:
                self._memory[self._file] = defaults
            else:
                save_registered_index(self._host.settings, self._file, defaults)
        except (OSError, ValueError) as exc:
            self._say(str(exc), "error")
            return False
        if self.current_type() in _SEQUENCE_TYPES:
            self._saved_steps = self._steps()  # later Sequence edits must not change this file by themselves
        self.refresh_registry(select=self._file)
        self._update_summary()
        self.file_registered.emit(self._file)
        return True

    def _locked(self) -> bool:
        """VB6 also refused registry changes while the changer was running."""
        if self._host.busy():
            self._say("Wait for the run to finish before changing the registry.", "warning")
            return True
        return False

    def refresh_registry(self, *, select: Path | None = None) -> None:
        if self._host.settings is None:
            self._registered, invalid = dict(self._memory), 0
        else:
            try:
                self._registered, invalid = read_registered_indexes(self._host.settings)
            except OSError as exc:
                self._say(str(exc), "error")
                return
        self.table.setRowCount(0)
        for path, defaults in self._registered.items():
            row = self.table.rowCount()
            self.table.insertRow(row)
            count = self.sample_count(path)
            steps = short_steps(defaults.treatment) if defaults.treatment.strip() else "From Sequence"
            for column, text in enumerate((path.stem, steps, describe_directions(defaults), str(defaults.avg_steps),
                                           "Missing" if count is None else str(count), str(path))):
                item = QtWidgets.QTableWidgetItem(text)
                item.setToolTip(defaults.treatment if column == 1 else str(path))
                if count is None:
                    item.setForeground(QtGui.QBrush(QtGui.QColor("#B91C1C")))
                self.table.setItem(row, column, item)
            self.table.item(row, 0).setData(QtCore.Qt.ItemDataRole.UserRole, str(path))
            if path == select:
                self.table.selectRow(row)
        if invalid:
            self._host.message(f"Skipped {invalid} unreadable registry entries.")
        self._update_actions()
        self.registry_changed.emit()

    def sample_names(self, path: Path) -> tuple[str, ...] | None:
        """The samples in a registered file, read again only when the file changes."""
        try:
            stamp = path.stat().st_mtime_ns
            known = self._counts.get(path)
            if known is None or known[0] != stamp:
                entries = read_checked_sample_index(path).entries
                known = self._counts[path] = (stamp, tuple(entry.specimen_name for entry in entries))
            return known[1]
        except (OSError, RuntimeError, ValueError, CsvError):
            return None

    def sample_count(self, path: Path) -> int | None:
        names = self.sample_names(path)
        return None if names is None else len(names)

    def registered(self) -> dict[Path, IndexQueueDefaults]:
        return dict(self._registered)

    def load_registered(self, path: Path) -> LoadedFile:
        return LoadedFile(path, read_checked_sample_index(path), self._registered[path])

    def _path_at(self, row: int) -> Path | None:
        item = self.table.item(row, 0)
        return None if item is None else Path(item.data(QtCore.Qt.ItemDataRole.UserRole))

    def _row_clicked(self, row: int, _column: int) -> None:
        if len(self.table.selectionModel().selectedRows()) == 1:  # don't break up a wider selection
            self.reload_row(row)

    def reload_row(self, row: int) -> None:
        """Show a registered file's settings in the form, as clicking it did in VB6."""
        path = self._path_at(row)
        if path is not None:
            self.open_file(path)

    def remove_selected(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        paths = [path for path in (self._path_at(index.row()) for index in rows) if path is not None]
        if not paths or self._locked() or not self.may_remove(paths):
            return
        try:
            for path in paths:
                if self._host.settings is None:
                    self._memory.pop(path, None)
                else:
                    remove_registered_index(self._host.settings, path)
        except OSError as exc:
            self._say(str(exc), "error")
            return
        self.refresh_registry()
        self._update_summary()

    def clear_registry(self) -> None:
        try:
            self._memory.clear()
            if self._host.settings is not None:
                clear_registered_indexes(self._host.settings)
        except OSError as exc:
            self._say(str(exc), "error")
            return
        self.refresh_registry()
        self._apply(IndexQueueDefaults("NRM", True, True, 1))  # VB6 put the form back to its defaults
        self._update_summary()
