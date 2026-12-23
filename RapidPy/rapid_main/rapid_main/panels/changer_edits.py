"""VB6's changer list edits for the Sample Queue page: add, insert, delete, close gaps, undo."""
from __future__ import annotations

from csv import Error as CsvError

from PySide6 import QtCore, QtWidgets

from rapid_main.changer_list import (
    close_gaps, cup_number, cups_from, next_ten, put, row_cup, row_key, same_settings, sample_key, settings_fields,
    tray_cups, without_cups, without_samples,
)
from rapid_main.panels.cup_grid import SamplePicker

_UNDO_STEPS = 30
_UNDECIDED = {"Interrupted", "Running", "Up Captured"}
_WAITING = {"Pending", "Rerun"}


def plural(count: int, noun: str = "sample") -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def name_cups(cups) -> str:
    cups = sorted(cups)
    if len(cups) == 1:
        return f"Cup {cups[0]}"
    if len(cups) > 2 and cups[-1] - cups[0] == len(cups) - 1:
        return f"Cups {cups[0]} to {cups[-1]}"
    return "Cups " + ", ".join(map(str, cups[:8])) + ("…" if len(cups) > 8 else "")


class ChangerEdits:
    """Every edit reads the rows, works out the new ones, then replaces them in one step."""

    # Shared by all edits
    def _geometry(self):
        """The tray, or ``None`` when it isn't known yet."""
        if self._host.geometry is None:
            return None
        try:
            return self._host.geometry()
        except (ValueError, AttributeError, TypeError):
            return None

    def _remember(self, label: str) -> None:
        self._undo.append((label, self.row_snapshot()))
        del self._undo[:-_UNDO_STEPS]
        self._show_undo()

    def forget_edits(self) -> None:
        """A run or a new registry makes earlier lists stale, so Undo must not bring them back."""
        self._undo.clear()
        self._show_undo()

    def _show_undo(self) -> None:
        self._undo_btn.setEnabled(bool(self._undo))
        self._undo_btn.setToolTip(f"Undo: {self._undo[-1][0]}" if self._undo else "Nothing to undo")

    def _edit(self, label: str, rows) -> None:
        self._remember(label)
        self.load_rows(rows)
        self._refresh_grid()
        self._refresh_position()
        self._host.message(f"{label}.")

    def undo_edit(self) -> bool:
        if self._busy() or not self._undo:
            return False
        label, rows = self._undo.pop()
        self.load_rows(rows)
        self._refresh_grid()
        self._show_undo()
        self._host.message(f"Undone: {label}.")
        return True

    def _choose(self, title: str, text: str, buttons) -> int:
        """Ask with named buttons. Returns the button's index, or -1 for Cancel."""
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Question, title, text, parent=self)
        Role = QtWidgets.QMessageBox.ButtonRole
        added = [box.addButton(name, Role.AcceptRole) for name in buttons]
        cancel = box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setEscapeButton(cancel)
        box.exec()
        return next((index for index, button in enumerate(added) if button is box.clickedButton()), -1)

    def rows_in(self, cup: int) -> list[int]:
        return [row for row in range(self._table.rowCount()) if cup_number(self._safe_cell(row, 1)) == cup]

    def _refresh_grid(self) -> None:
        geometry = self._geometry()
        self._cups_btn.setEnabled(geometry is not None)
        self._list_views.setCurrentIndex(0 if geometry is not None and self._cups_btn.isChecked() else 1)
        if geometry is None:
            return
        every = range(geometry.slot_min, geometry.slot_max + 1)
        self._cup_views.set_tray(every, [cup for cup in every if geometry.is_empty(cup)], xy=geometry.use_xy_table)
        self._stage_btn.setVisible(bool(geometry.use_xy_table))
        held: dict[int, list[tuple[str, str]]] = {}
        outside = 0
        cups = set(tray_cups(geometry))
        for row in range(self._table.rowCount()):
            cup = cup_number(self._safe_cell(row, 1))
            if cup in cups:
                held.setdefault(cup, []).append((self._safe_cell(row, 2), self._safe_cell(row, 5)))
            else:
                outside += 1
        self._cup_views.set_samples(held)
        self._outside.setText(f"{plural(outside)} without a usable cup. Open Details to fix "
                              f"{'it' if outside == 1 else 'them'}.")
        self._outside.setVisible(bool(outside))

    # Adding files
    def _listed(self) -> set[tuple[str, str]]:
        return {row_key(row) for row in self.row_snapshot()}

    def place_samples(self, planned, geometry, first: int, *, ascending: bool) -> int:
        """Give ``planned`` ``(entry, options)`` their cups and return how many were added.

        Samples already in the list are left where they are. When all of them are, the operator may
        move them. Cups in use and samples that don't fit are the operator's choice, as in VB6.
        """
        if not planned:
            return 0
        if not geometry.slot_min <= first <= geometry.slot_max:
            raise ValueError("The first cup is outside the tray.")
        rows = self.row_snapshot()
        listed = {row_key(row): row for row in rows}

        def key(item):
            entry, options = item
            return sample_key(options["source_file"], entry.sample_set, entry.specimen_name)

        entries = [item for item in planned if key(item) not in listed]
        if not entries:
            keys = {key(item) for item in planned}
            if any(listed[name].get("status") in _UNDECIDED for name in keys):
                raise ValueError("Choose Run again, Skip or Abort for the interrupted samples first.")
            text = (f"{'This sample is' if len(keys) == 1 else f'All {len(keys)} samples are'} already in the "
                    f"changer list. Move {'it' if len(keys) == 1 else 'them'} to start at cup {first}? "
                    "They will be measured again.")
            if self._choose("Add to changer list", text, ["Move"]) != 0:
                return 0
            rows, entries = without_samples(rows, keys), list(planned)
        taken = {row_cup(row): row["sample_name"] for row in rows}
        cups = cups_from(geometry, first, ascending=ascending)[:len(entries)]
        clash = [cup for cup in cups if cup in taken]
        if clash:
            held = ", ".join(taken[cup] for cup in sorted(clash)[:4]) + ("…" if len(clash) > 4 else "")
            choice = self._choose("Add to changer list",
                                  f"{name_cups(clash)} already {'holds' if len(clash) == 1 else 'hold'} {held}. "
                                  "Replace, or use only empty cups?", ["Replace", "Use empty cups"])
            if choice < 0:
                return 0
            if choice == 0:
                rows = without_cups(rows, clash)
            else:
                cups = cups_from(geometry, first, ascending=ascending, skip=taken)[:len(entries)]
        short = len(entries) - len(cups)
        if short:
            if not cups:
                raise ValueError(f"There is no empty cup from cup {first} on.")
            left = ", ".join(entry.specimen_name for entry, _ in entries[len(cups):][:4]) + ("…" if short > 4 else "")
            if self._choose("Add to changer list",
                            f"{plural(short)} won't fit: {left}. Add only the first {len(cups)}?",
                            [f"Add {len(cups)}"]) != 0:
                return 0
        for cup, (entry, options) in zip(cups, entries):
            fields = {name: options[name] for name in ("do_up", "do_both", "avg_steps")}
            rows.append({"position": f"A{cup}", "sample_name": entry.specimen_name, "sample_set": entry.sample_set,
                         "status": "Pending", "source_file": options["source_file"],
                         **settings_fields(options["treatment"], **fields)})
        self._edit(f"Added {plural(len(cups))}", rows)
        return len(cups)

    # One cup, as in VB6's Sample menu
    def cup_menu(self, cup: int, parent=None) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(parent or self)
        rows = self.rows_in(cup)
        held = self._safe_cell(rows[0], 2) if rows else ""
        title = menu.addAction(f"Cup {cup}: {held or 'empty'}")
        title.setEnabled(False)
        menu.addSeparator()
        edits = []
        if rows:
            edits.append(menu.addAction("Delete", lambda: self.empty_cup(cup)))
        edits.append(menu.addAction(f"Insert Sample (replaces {held})…" if rows else "Insert Sample…",
                                    lambda: self.insert_sample(cup)))
        edits.append(menu.addAction("Add files from this cup", lambda: self._first_spin.setValue(cup)))
        if rows:
            menu.addAction("Sample Info", lambda: self._show_sample_info(rows[0]))
        edits.append(menu.addAction("Delete this and next 9 cups", lambda: self.delete_next(cup)))
        edits.append(menu.addAction("Delete without Gap" if rows else "Close this gap",
                                    lambda: self.delete_without_gap(cup)))
        if rows:
            menu.addSeparator()
            edits.extend(self._add_row_actions(menu, rows[0]))
        if self._host.busy():
            for action in edits:
                action.setEnabled(False)
        return menu

    def _add_row_actions(self, menu, row: int) -> list:
        status = self._safe_cell(row, 5)
        actions = []

        def add(text, value):
            actions.append(menu.addAction(text, lambda: self._mark(row, value)))

        if status == "Interrupted":
            for text, choice in (("Run again", "rerun"), ("Skip", "skip"), ("Abort", "abort")):
                actions.append(menu.addAction(text, lambda choice=choice: self.apply_recovery_to_row(row, choice)))
        elif status in _WAITING:
            add("Skip this sample", "Skipped")
        else:
            add("Measure again", "Pending")
        marks = menu.addMenu("Mark as")
        actions.append(marks.menuAction())
        for text in ("Pending", "Done", "Skipped", "Error"):
            marks.addAction(text, lambda text=text: self._mark(row, text))
        actions.append(menu.addAction("File settings…", lambda: self.edit_file_settings(row)))
        return actions

    def _mark(self, row: int, status: str) -> None:
        self.mark_rows([row], status)

    def mark_rows(self, rows, status: str) -> int:
        rows = [row for row in rows if 0 <= row < self._table.rowCount()]
        if not rows or self._busy():
            return 0
        self._remember(f"Marked {self._safe_cell(rows[0], 2) if len(rows) == 1 else plural(len(rows))} {status}")
        for row in rows:
            interrupted = self._safe_cell(row, 5) == "Interrupted"
            self._set_status(row, "Rerun" if interrupted and status == "Pending" else status)
        return len(rows)

    def _show_cup_menu(self, cups, point: QtCore.QPoint) -> None:
        menu = self.cup_menu(cups[0]) if len(cups) == 1 else self.group_menu(
            [row for cup in cups for row in self.rows_in(cup)], cups)
        menu.exec(point)
        menu.deleteLater()

    def group_menu(self, rows, cups, parent=None) -> QtWidgets.QMenu:
        """The menu for several cups or list lines. Each choice is one edit, so one Undo reverts it."""
        rows, cups = list(rows), list(cups)
        menu = QtWidgets.QMenu(parent or self)
        menu.addAction(f"{plural(len(cups), 'cup')} selected, {plural(len(rows))}").setEnabled(False)
        menu.addSeparator()
        waiting = [row for row in rows if self._safe_cell(row, 5) in _WAITING]
        others = [row for row in rows if row not in waiting]
        locked = self._host.busy()

        def add(target, text, action, enabled=True):
            target.addAction(text, action).setEnabled(bool(enabled) and not locked)

        add(menu, f"Delete {plural(len(rows))}", lambda: self.delete_rows(rows), rows)
        add(menu, "Delete without Gap" if rows else "Close these gaps", lambda: self.delete_without_gap(*cups), cups)
        menu.addSeparator()
        add(menu, f"Skip {plural(len(waiting))}", lambda: self.mark_rows(waiting, "Skipped"), waiting)
        add(menu, f"Measure {plural(len(others))} again", lambda: self.mark_rows(others, "Pending"), others)
        marks = menu.addMenu("Mark as")
        marks.setEnabled(bool(rows) and not locked)
        for text in ("Pending", "Done", "Skipped", "Error"):
            add(marks, text, lambda text=text: self.mark_rows(rows, text), rows)
        return menu

    def empty_cup(self, cup: int) -> bool:
        return bool(self.empty_cups((cup,)))

    def empty_cups(self, cups) -> int:
        return self.delete_rows([row for cup in cups for row in self.rows_in(cup)])

    def delete_rows(self, rows) -> int:
        """Take list lines out and leave their cups empty."""
        gone = {row for row in rows if 0 <= row < self._table.rowCount()}
        if not gone or self._busy():
            return 0
        first = min(gone)
        label = f"Deleted {self._safe_cell(first, 2)}" if len(gone) == 1 else f"Deleted {plural(len(gone))}"
        self._edit(label, [row for index, row in enumerate(self.row_snapshot()) if index not in gone])
        return len(gone)

    def _show_selection(self) -> None:
        count = len(self._grid.selected_cups()) if self._list_views.currentIndex() == 0 else len(
            self._table.selectionModel().selectedRows())
        noun = "cup" if self._list_views.currentIndex() == 0 else "line"
        total = plural(self._table.rowCount())
        self._count_lbl.setText(total if count < 2 else f"{total}, {count} {noun}s selected")
        self._count_lbl.setToolTip("" if count < 2 else "Right-click the selection for its menu, or press Delete.")

    def delete_next(self, cup: int) -> int:
        """Empty this cup and the nine after it."""
        if self._busy():
            return 0
        rows = self.row_snapshot()
        kept = without_cups(rows, next_ten(cup))
        gone = len(rows) - len(kept)
        if gone:
            self._edit(f"Deleted {plural(gone)} from cups {cup} to {next_ten(cup)[-1]}", kept)
        return gone

    def delete_without_gap(self, *cups: int) -> bool:
        """Empty these cups and move the samples after them, in load order, to fill the gaps."""
        geometry = self._geometry()
        if self._busy() or geometry is None:
            return False
        cups = sorted(set(cups) & set(tray_cups(geometry)))
        if not cups:
            return False
        before = self.row_snapshot()
        rows = close_gaps(before, geometry, cups, ascending=self._order_radios[0].isChecked())
        if rows == before:
            return False
        held = [row for cup in cups for row in self.rows_in(cup)]
        if not held:
            label = f"Closed {plural(len(cups), 'gap')}"
        elif len(held) == 1:
            label = f"Deleted {self._safe_cell(held[0], 2)} and closed the gap"
        else:
            label = f"Deleted {plural(len(held))} and closed the gaps"
        self._edit(label, rows)
        return True

    def insert_sample(self, cup: int) -> bool:
        """Put one registered sample in ``cup``. It leaves any other cup it was in."""
        if self._busy():
            return False
        held = {row_key(row): row_cup(row) for row in self.row_snapshot()}
        samples, problems = [], []
        for path in self._files.registered():
            try:
                file = self._files.load_registered(path)
                treatment = file.defaults.resolve_treatment(" → ".join(self._host.sequence()) or "NRM")
            except (OSError, RuntimeError, ValueError, CsvError) as exc:
                problems.append(f"{path.name}: {exc}")
                continue
            fields = settings_fields(treatment, do_up=file.defaults.do_up, do_both=file.defaults.do_both,
                                     avg_steps=file.defaults.avg_steps)
            for entry in file.registrations.entries:
                row = {"position": f"A{cup}", "sample_name": entry.specimen_name, "sample_set": entry.sample_set,
                       "status": "Pending", "source_file": str(path), **fields}
                samples.append((entry.specimen_name, path.stem, held.get(row_key(row)), row))
        if not samples:
            QtWidgets.QMessageBox.information(self, "Insert sample", "\n".join(problems) or
                                              "No files in the registry yet. Add a SAM file to the registry first.")
            return False
        dialog = SamplePicker(self, cup, samples)
        accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        chosen = dialog.chosen()
        dialog.deleteLater()
        if not accepted or chosen is None or self._busy():
            return False
        self._edit(f"Put {chosen[0]} in cup {cup}", put(self.row_snapshot(), chosen[3]))
        return True

    # Typed cups
    def next_cup(self) -> int:
        """The cup to offer for one more sample."""
        geometry = self._geometry()
        if geometry is None:
            return self._table.rowCount() + 1
        return self._offer(geometry) or geometry.slot_min

    def make_room(self, position: str, name: str, sample_set: str = "", source_file: str = "") -> bool:
        """Check a typed cup, and clear it and the sample's old cup. Asks before replacing a sample."""
        if self._busy():
            return False
        cup, geometry = cup_number(position), self._geometry()
        problem = ""
        if cup is None:
            problem = "Type a cup number."
        elif geometry is not None and cup not in tray_cups(geometry):
            problem = (f"Cup {cup} is the open hole." if geometry.slot_min <= cup <= geometry.slot_max
                       else f"This tray has cups {geometry.slot_min} to {geometry.slot_max}.")
        if problem:
            QtWidgets.QMessageBox.warning(self, "Changer cup", problem)
            return False
        rows, key = self.row_snapshot(), sample_key(source_file, sample_set, name)
        others = [row["sample_name"] for row in rows if row_cup(row) == cup and row_key(row) != key]
        if others and self._choose("Changer cup", f"Cup {cup} already holds {others[0]}. Replace it?", ["Replace"]) != 0:
            return False
        kept = without_samples(without_cups(rows, (cup,)), (key,))
        self._remember(f"Put {name} in cup {cup}")
        if len(kept) != len(rows):
            self.load_rows(kept)
        return True

    # Following the registry
    def _follow_registry(self, path) -> None:
        """Listed samples take the settings their file was just registered with, as in VB6."""
        source = sample_key(str(path), "", "")[0]
        rows = self.row_snapshot()
        mine = [row for row in rows if row_key(row)[0] == source]
        if not mine or self._host.busy():
            return
        try:
            file = self._files.load_registered(path)
            fields = settings_fields(file.defaults.resolve_treatment(" → ".join(self._host.sequence()) or "NRM"),
                                     do_up=file.defaults.do_up, do_both=file.defaults.do_both,
                                     avg_steps=file.defaults.avg_steps)
        except (OSError, RuntimeError, ValueError, CsvError) as exc:
            self._host.message(f"The changer list still has the old settings: {exc}")
            return
        names = {entry.specimen_name for entry in file.registrations.entries}
        gone = [row for row in mine if row["sample_name"] not in names and row["status"] in _WAITING]
        waiting = [row for row in mine if row not in gone and row["status"] in _WAITING and not same_settings(row, fields)]
        finished = [row for row in mine if row["sample_name"] in names and row["status"] not in _WAITING | _UNDECIDED
                    and not same_settings(row, fields)]
        if finished and self._choose(
                "Update registry", f"{plural(len(finished))} of {path.stem} in the changer list "
                f"{'has' if len(finished) == 1 else 'have'} already run. Measure {'it' if len(finished) == 1 else 'them'} "
                f"again with {fields['treatment']}?", ["Measure again"]) == 0:
            for row in finished:
                row["status"] = "Pending"
            waiting += finished
        if not waiting and not gone:
            return
        for row in waiting:
            row.update(fields)
        kept = [row for row in rows if not any(row is item for item in gone)]
        self.load_rows(kept)
        self.forget_edits()
        self._refresh_grid()
        self._host.message(f"Updated {plural(len(waiting))} in the changer list."
                           + (f" Removed {plural(len(gone))} no longer in {path.name}." if gone else ""))

    def _may_remove_files(self, paths) -> bool:
        """Removing files from the registry also takes their samples out of the changer list."""
        if self._busy():
            return False
        sources = {sample_key(str(path), "", "")[0] for path in paths}
        rows = self.row_snapshot()
        kept = [row for row in rows if row_key(row)[0] not in sources]
        gone = len(rows) - len(kept)
        if gone:
            if self._choose("Remove from registry", f"This also takes {plural(gone)} of "
                            f"{paths[0].stem if len(paths) == 1 else plural(len(paths), 'file')} out of the changer "
                            "list. Saved data is kept.", ["Remove"]) != 0:
                return False
            self.load_rows(kept)
        self.forget_edits()
        self._refresh_grid()
        return True
