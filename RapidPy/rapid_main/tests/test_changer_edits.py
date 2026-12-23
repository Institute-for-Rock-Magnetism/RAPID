"""VB6's sample list operations, and the VB6 faults RAPID must not repeat."""
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from rapid_main.changer_list import close_gap, cups_from
from rapid_main.panels.cup_grid import SamplePicker
from rapid_main.panels.sample_loading import LoadingHost
from rapid_main.panels.sample_queue import SampleQueuePanel, _read_queue_rows
from rapid_main.panels.stage_picker import CupViews
from rapid_main.queue_compiler import QueueOptions, compile_queue
from rapid_main.queue_station import QueueStationGeometry

TRAY = QueueStationGeometry("Small tray", True, 1, 12, 6, 1.0)
CHAIN = QueueStationGeometry("Chain", False, 1, 8, 4, 1.0)


def rows_at(**cups):
    return [{"position": f"A{cup}", "sample_name": name, "sample_set": "S", "status": "Pending"}
            for name, cup in cups.items()]


def placed(rows):
    return {row["sample_name"]: int(row["position"].lstrip("A")) for row in rows}


class ListRuleTests(unittest.TestCase):
    def test_closing_a_gap_steps_over_the_open_hole_and_never_repeats_the_last_sample(self):
        rows = close_gap(rows_at(A=4, B=5, C=7, D=8), TRAY, 4, ascending=True)
        self.assertEqual(placed(rows), {"B": 4, "C": 5, "D": 7})
        self.assertEqual(placed(close_gap(rows_at(A=10, B=11, C=12), TRAY, 10, ascending=True)), {"B": 10, "C": 11})

    def test_closing_a_gap_follows_a_descending_load_order(self):
        self.assertEqual(placed(close_gap(rows_at(A=8, B=7, C=5, X=9), TRAY, 8, ascending=False)),
                         {"B": 8, "C": 7, "X": 9})

    def test_a_tray_ends_at_its_edge_and_a_chain_goes_round(self):
        self.assertEqual(cups_from(TRAY, 11, ascending=True), [11, 12])
        self.assertEqual(cups_from(TRAY, 2, ascending=False), [2, 1])
        self.assertEqual(cups_from(CHAIN, 7, ascending=True), [7, 1, 2, 3, 5, 6])

    def test_starting_on_the_open_hole_does_not_lose_the_first_sample(self):
        self.assertEqual(cups_from(TRAY, 6, ascending=True)[0], 7)


class ChangerEditTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.busy = False
        self.messages = []
        self.panel = SampleQueuePanel(host=LoadingHost(
            geometry=lambda: TRAY, busy=lambda: self.busy, place=self.place, message=self.messages.append,
            data_dir=lambda: str(self.folder)))
        self.addCleanup(self.panel.deleteLater)
        self.files = self.panel.files
        for kind in ("critical", "warning", "information"):
            self.enterContext(patch.object(QtWidgets.QMessageBox, kind, side_effect=lambda *args: self.fail(args[2])))

    def place(self, files, first, *, ascending):
        planned = [(entry, dict(treatment=file.defaults.treatment, source_file=str(file.path), do_up=file.defaults.do_up,
                                do_both=file.defaults.do_both, avg_steps=file.defaults.avg_steps))
                   for file in files for entry in file.registrations.entries]
        return self.panel.place_samples(planned, TRAY, first, ascending=ascending)

    def write(self, code, count):
        path = self.folder / code / f"{code}.sam"
        path.parent.mkdir(exist_ok=True)
        names = "\n".join(f"{code}-{number}" for number in range(1, count + 1))
        path.write_text(f"CIT\n{code}\n 44.1 -103.5   8.2\n{names}\n", encoding="ascii")
        return path.resolve()

    def register(self, code, count):
        path = self.write(code, count)
        self.assertTrue(self.files.open_file(path))
        self.assertTrue(self.files.add_to_registry())
        return path

    def fill(self, code="A", count=4, first=None):
        path = self.register(code, count)
        self.panel._source_box.setCurrentIndex(self.panel._source_box.findData(str(path)))
        if first:
            self.panel._first_spin.setValue(first)
        self.assertTrue(self.panel.add_to_list())
        return path

    def cups(self):
        return placed(self.panel.row_snapshot())

    def answer(self, value):
        return patch.object(self.panel, "_choose", return_value=value)

    def menu(self, cup):
        menu = self.panel.cup_menu(cup)
        return {action.text(): action for action in menu.actions() if action.text()}, menu

    def test_delete_leaves_a_gap_and_delete_without_gap_closes_it(self):
        self.fill(count=5, first=3)
        self.assertEqual(self.cups(), {"A-1": 3, "A-2": 4, "A-3": 5, "A-4": 7, "A-5": 8})
        actions, _menu = self.menu(4)
        actions["Delete"].trigger()
        self.assertEqual(self.cups(), {"A-1": 3, "A-3": 5, "A-4": 7, "A-5": 8})
        self.assertEqual(self.panel._grid.text_at(4), "")
        actions, _menu = self.menu(3)
        actions["Delete without Gap"].trigger()
        self.assertEqual(self.cups(), {"A-3": 4, "A-4": 5, "A-5": 7})
        self.assertTrue(self.panel.undo_edit())
        self.assertTrue(self.panel.undo_edit())
        self.assertEqual(len(self.cups()), 5)

    def test_delete_next_counts_cups_not_list_lines(self):
        self.fill(count=5)
        self.panel.load_rows([*self.panel.row_snapshot(), *rows_at(Far=12)])
        self.assertEqual(self.panel.delete_next(2), 4)
        self.assertEqual(self.cups(), {"A-1": 1, "Far": 12})
        self.assertEqual(self.panel.delete_next(12), 1)  # runs past the last cup

    def test_a_deleted_sample_can_be_added_again_without_repeating_the_others(self):
        self.fill(count=4)
        self.panel.empty_cup(2)
        self.panel._first_spin.setValue(2)
        self.assertIn("1 sample from cup 2", self.panel._placement.text())
        self.assertTrue(self.panel.add_to_list())
        self.assertEqual(self.cups(), {"A-1": 1, "A-3": 3, "A-4": 4, "A-2": 2})

    def test_adding_a_listed_file_again_moves_it(self):
        self.fill(count=3)
        self.panel._first_spin.setValue(8)
        with self.answer(-1):
            self.assertFalse(self.panel.add_to_list())
        self.assertEqual(self.cups(), {"A-1": 1, "A-2": 2, "A-3": 3})
        with self.answer(0):
            self.assertTrue(self.panel.add_to_list())
        self.assertEqual(self.cups(), {"A-1": 8, "A-2": 9, "A-3": 10})

    def test_cups_in_use_are_replaced_or_stepped_over_only_when_asked(self):
        self.fill("A", 2, first=2)
        path = self.register("B", 3)
        for reply, expected in ((-1, {"A-1": 2, "A-2": 3}),
                                (1, {"A-1": 2, "A-2": 3, "B-1": 1, "B-2": 4, "B-3": 5}),
                                (0, {"B-1": 1, "B-2": 2, "B-3": 3})):
            self.panel._source_box.setCurrentIndex(self.panel._source_box.findData(str(path)))
            self.panel._first_spin.setValue(1)
            with self.subTest(reply=reply), self.answer(reply):
                self.assertEqual(self.panel.add_to_list(), reply >= 0)
                self.assertEqual(self.cups(), expected)
            if reply == 1:
                self.panel.undo_edit()

    def test_samples_that_do_not_fit_are_left_out_only_when_asked(self):
        self.register("A", 4)
        self.panel._first_spin.setValue(11)
        with self.answer(0):
            self.assertTrue(self.panel.add_to_list())
        self.assertEqual(self.cups(), {"A-1": 11, "A-2": 12})

    def test_the_offered_cup_goes_back_to_free_cups_and_a_full_tray_offers_to_clear(self):
        self.fill("A", 11)
        self.panel.empty_cup(5)
        self.register("B", 1)
        self.assertEqual(self.panel._first_spin.value(), 5)
        self.panel._source_box.setCurrentIndex(self.panel._source_box.count() - 1)
        self.assertTrue(self.panel.add_to_list())
        self.register("C", 1)
        with self.answer(0):
            self.assertFalse(self.panel.add_to_list())
        self.assertEqual((self.cups(), self.panel._first_spin.value()), ({}, 1))

    def test_insert_sample_replaces_and_moves_and_can_be_cancelled(self):
        self.fill(count=3)
        Code = QtWidgets.QDialog.DialogCode
        pick = lambda name: lambda dialog: next(sample for sample in dialog._samples if sample[0] == name)
        with patch.object(SamplePicker, "exec", return_value=Code.Rejected):
            self.assertFalse(self.panel.insert_sample(2))
        with (patch.object(SamplePicker, "exec", return_value=Code.Accepted),
              patch.object(SamplePicker, "chosen", pick("A-3"))):
            self.assertTrue(self.panel.insert_sample(2))
        self.assertEqual(self.cups(), {"A-1": 1, "A-3": 2})
        self.assertEqual(self.panel._grid.text_at(3), "")

    def test_picker_needs_a_choice(self):
        picker = SamplePicker(None, 3, [("A-1", "A", 1, {}), ("A-2", "A", None, {})])
        self.addCleanup(picker.deleteLater)
        ok = picker.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self.assertEqual(picker.chosen()[0], "A-2")  # the first one without a cup
        picker.search.setText("nothing")
        self.assertIsNone(picker.chosen())
        self.assertFalse(ok.isEnabled())

    def test_registering_again_updates_the_listed_samples(self):
        path = self.fill(count=3)
        self.panel._set_status(0, "Done")
        self.write("A", 2)  # the file lost a sample
        self.files.open_file(path)
        self.files.type_buttons["TT"].click()
        self.files.level.setValue(150)
        with self.answer(0) as asked:
            self.assertTrue(self.files.add_to_registry())
        self.assertIn("Measure it again with TT150", asked.call_args.args[1])
        rows = self.panel.row_snapshot()
        self.assertEqual([(row["sample_name"], row["treatment"], row["status"]) for row in rows],
                         [("A-1", "TT150", "Pending"), ("A-2", "TT150", "Pending")])

    def test_looking_at_another_file_does_not_change_a_registered_one(self):
        first = self.register("A", 2)
        second = self.write("B", 2)
        before = self.files.registered()
        self.files.reload_row(0)
        self.files.type_buttons["TT"].click()
        self.files.open_file(second)
        self.assertEqual(self.files.registered(), before)
        self.assertEqual(list(before), [first])

    def test_removing_a_file_takes_its_samples_out_of_the_list(self):
        self.fill("A", 2)
        self.fill("B", 2)
        self.files.table.selectRow(0)
        with self.answer(-1):
            self.files.remove_button.click()
        self.assertEqual((len(self.files.registered()), len(self.cups())), (2, 4))
        with self.answer(0):
            self.files.remove_button.click()
        self.assertEqual((len(self.files.registered()), set(self.cups())), (1, {"B-1", "B-2"}))

    def test_everything_is_locked_during_a_run(self):
        self.fill(count=3)
        before, registry = self.panel.row_snapshot(), self.files.registered()
        self.busy = True
        for action in ("Delete", "Delete without Gap", "Delete this and next 9 cups", "Skip this sample"):
            actions, _menu = self.menu(1)
            self.assertFalse(actions[action].isEnabled(), action)
        self.panel.empty_cup(1), self.panel.delete_next(1), self.panel.delete_without_gap(1)
        self.panel.insert_sample(1), self.panel.undo_edit(), self.panel.add_to_list(), self.panel.delete_row(0)
        self.files.table.selectRow(0)
        self.files.remove_selected()
        self.files.blocks.setValue(5)
        self.assertFalse(self.files.add_to_registry())
        self.assertEqual((self.panel.row_snapshot(), self.files.registered()), (before, registry))
        delegate = self.panel._table.itemDelegateForColumn(1) or self.panel._table.itemDelegate()
        self.assertIsNone(delegate.createEditor(self.panel._table, QtWidgets.QStyleOptionViewItem(),
                                                self.panel._table.model().index(0, 1)))

    def test_undo_does_not_bring_back_a_list_from_before_a_run(self):
        self.fill(count=2)
        samples, _errors = _read_queue_rows(self.panel._table)
        command = next(item for item in compile_queue(samples, QueueOptions(), strict=True) if item.command_type == "Meas")
        self.assertTrue(self.panel.set_queue_command_status(command, "Done"))
        self.assertFalse(self.panel.undo_edit())
        self.assertEqual(self.panel._safe_cell(0, 5), "Done")

    def test_numbering_in_order_steps_over_the_open_hole(self):
        self.fill(count=3)
        self.panel.apply_sequential_positions(5)
        self.assertEqual(list(self.cups().values()), [5, 7, 8])
        with self.assertRaisesRegex(ValueError, "Only 2 cups"):
            self.panel.apply_sequential_positions(11)

    def test_typed_cups_are_checked(self):
        self.fill(count=2)
        self.assertEqual(self.panel.next_cup(), 3)
        for text, reason in (("6", "open hole"), ("40", "cups 1 to 12"), ("x", "Type a cup")):
            with (self.subTest(text=text), patch.object(QtWidgets.QMessageBox, "warning") as warning):
                self.assertFalse(self.panel.make_room(text, "New"))
                self.assertIn(reason, warning.call_args.args[2])
        with self.answer(0):
            self.assertTrue(self.panel.make_room("2", "New"))
        self.assertEqual(self.cups(), {"A-1": 1})

    def test_deleting_a_command_keeps_the_sample_but_does_not_measure_it(self):
        self.fill(count=3)
        self.panel.show_page(2)
        rows = [index for index, row in enumerate(self.panel.record.rows) if row.sample == "A-2"]
        self.assertFalse(self.panel._delete_command_btn.isEnabled())
        self.panel._commands.selectRow(rows[0])
        self.assertTrue(self.panel._delete_command_btn.isEnabled())
        self.panel._delete_command_btn.click()
        self.assertNotIn("A-2", {row.sample for row in self.panel.record.rows})
        self.assertEqual((self.cups()["A-2"], self.panel._safe_cell(1, 5)), (2, "Skipped"))

    def test_grid_click_opens_the_cup_and_the_open_hole_does_not(self):
        self.fill(count=2)
        self.panel.show_page(1)
        self.panel.resize(1100, 700)
        self.panel.show()
        self.app.processEvents()
        grid, asked = self.panel._grid, []
        grid.menu_requested.disconnect()
        grid.menu_requested.connect(lambda cups, _point: asked.extend(cups))
        for cup in (2, 6, 9):
            QtTest.QTest.mouseClick(grid.viewport(), QtCore.Qt.MouseButton.LeftButton,
                                    pos=grid.visualItemRect(grid._items[cup]).center())
        self.assertEqual(asked, [2, 9])
        grid.select_cup(1)
        QtTest.QTest.keyClick(grid, QtCore.Qt.Key.Key_Delete)
        self.assertEqual(self.cups(), {"A-2": 2})
        for width in (400, 760, 1500):
            self.panel.resize(width, 700)
            self.app.processEvents()
            self.assertEqual(grid.text_at(2), "A-2")

    def show_grid(self):
        self.panel.show_page(1)
        self.panel.resize(1100, 700)
        self.panel.show()
        self.app.processEvents()
        grid, asked = self.panel._grid, []
        grid.menu_requested.disconnect()
        grid.menu_requested.connect(lambda cups, _point: asked.append(cups))
        Mouse, NoKey = QtCore.Qt.MouseButton, QtCore.Qt.KeyboardModifier.NoModifier

        def click(cup, held=NoKey, button=Mouse.LeftButton):
            QtTest.QTest.mouseClick(grid.viewport(), button, held, grid.visualItemRect(grid._items[cup]).center())

        return grid, asked, click

    def test_several_cups_are_selected_with_the_mouse(self):
        self.fill(count=9)
        grid, asked, click = self.show_grid()
        Key, Mouse = QtCore.Qt.KeyboardModifier, QtCore.Qt.MouseButton
        click(2)
        click(8, Key.ShiftModifier)
        self.assertEqual(grid.selected_cups(), [2, 3, 4, 5, 7, 8])  # never the open hole
        click(4, Key.ControlModifier)
        click(10, Key.ControlModifier)
        self.assertEqual(grid.selected_cups(), [2, 3, 5, 7, 8, 10])
        self.assertIn("6 cups selected", self.panel._count_lbl.text())
        self.assertEqual(asked, [[2]], "only a plain click opens the menu by itself")
        click(5, button=Mouse.RightButton)
        self.assertEqual(asked[-1], [2, 3, 5, 7, 8, 10])
        click(1, button=Mouse.RightButton)
        self.assertEqual(asked[-1], [1])
        spot = lambda cup: grid.visualItemRect(grid._items[cup]).center()
        QtTest.QTest.mousePress(grid.viewport(), Mouse.LeftButton, Key.NoModifier, spot(3))
        for cup in (4, 5, 7):
            grid.mouseMoveEvent(QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, QtCore.QPointF(spot(cup)),
                                                  QtCore.QPointF(grid.viewport().mapToGlobal(spot(cup))),
                                                  Mouse.NoButton, Mouse.LeftButton, Key.NoModifier))
        QtTest.QTest.mouseRelease(grid.viewport(), Mouse.LeftButton, Key.NoModifier, spot(7))
        self.assertEqual((grid.selected_cups(), len(asked)), ([3, 4, 5, 7], 3))
        self.panel.resize(500, 700)
        self.app.processEvents()
        self.assertEqual(grid.selected_cups(), [3, 4, 5, 7])
        QtTest.QTest.keyClick(grid, QtCore.Qt.Key.Key_Delete)
        self.assertEqual(sorted(self.cups().values()), [1, 2, 8, 9, 10])
        self.panel.undo_edit()
        self.assertEqual(len(self.cups()), 9)
        QtTest.QTest.keyClick(grid, QtCore.Qt.Key.Key_A, Key.ControlModifier)
        self.assertEqual(len(grid.selected_cups()), 9)

    def test_the_stage_and_the_grid_share_one_selection(self):
        self.fill(count=9)
        self.panel.show_page(1)
        self.panel.resize(1500, 800)
        self.panel.show()
        self.app.processEvents()
        stage, grid, asked = self.panel.stage, self.panel._grid, []
        self.assertTrue(stage.isVisible())
        views = self.panel._cup_views
        views.menu_requested.disconnect()
        views.menu_requested.connect(lambda cups, _point: asked.append(cups))
        Key, Mouse = QtCore.Qt.KeyboardModifier, QtCore.Qt.MouseButton

        def click(cup, held=Key.NoModifier, button=Mouse.LeftButton):
            QtTest.QTest.mouseClick(stage, button, held, stage._centers[cup].toPoint())

        click(3)
        self.assertEqual((grid.selected_cups(), asked), ([3], [[3]]))
        click(8, Key.ShiftModifier)
        click(4, Key.ControlModifier)
        self.assertEqual(grid.selected_cups(), [3, 5, 7, 8])
        click(6), click(40)  # the open hole, and a cup this small tray doesn't have
        self.assertEqual((grid.selected_cups(), len(asked)), ([], 1))
        grid.select_cups([2, 9])
        self.assertEqual(stage.chosen(), {2, 9})
        click(9, button=Mouse.RightButton)
        self.assertEqual(asked[-1], [2, 9])
        # A box round the first cups of the tray's first row.
        reach = QtCore.QPointF(stage._cup_radius(), stage._cup_radius())
        inside = {cup for cup in range(1, 5)}
        points = [stage._centers[cup] for cup in inside]
        start = QtCore.QPointF(min(p.x() for p in points), min(p.y() for p in points)) - reach
        end = QtCore.QPointF(max(p.x() for p in points), max(p.y() for p in points)) + reach
        QtTest.QTest.mousePress(stage, Mouse.LeftButton, Key.NoModifier, start.toPoint())
        stage.mouseMoveEvent(QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, end, QtCore.QPointF(stage.mapToGlobal(end)),
                                               Mouse.NoButton, Mouse.LeftButton, Key.NoModifier))
        self.assertFalse(stage.grab().isNull())
        QtTest.QTest.mouseRelease(stage, Mouse.LeftButton, Key.NoModifier, end.toPoint())
        self.assertTrue(inside <= set(grid.selected_cups()), grid.selected_cups())
        self.assertEqual(len(asked), 2)
        grid.select_cups([2, 9])
        QtTest.QTest.keyClick(grid, QtCore.Qt.Key.Key_Delete)
        self.assertNotIn("A-2", self.cups())

    def test_the_stage_gives_way_when_there_is_no_room(self):
        views, room = CupViews(), []
        self.addCleanup(views.deleteLater)
        views.room_changed.connect(room.append)
        views.set_tray(range(1, 101), [46], xy=True)
        views.show()
        for size, shown in (((900, 400), True), ((500, 400), False), ((500, 700), True)):
            views.resize(*size)
            self.app.processEvents()
            self.assertEqual(views.stage.isVisible(), shown, size)
        self.assertEqual(room[-2:], [False, True])
        views.set_tray(range(1, 101), [46], xy=False)  # a chain has no tray to show
        self.assertFalse(views.stage.isVisible())

    def test_the_stage_marks_the_cups_add_would_fill(self):
        self.fill(count=2)
        self.register("B", 3)
        self.panel._first_spin.setValue(5)
        self.assertEqual(self.panel.stage._marked, {5, 7, 8})
        self.assertIn("next: B-1", self.panel.stage._cup_text(5))
        next(action for action in self.panel.cup_menu(9).actions() if action.text() == "Add files from this cup").trigger()
        self.assertEqual(self.panel.stage._marked, {9, 10, 11})
        self.assertTrue(self.panel.add_to_list())
        self.assertEqual(self.panel.stage._marked, set())

    def test_group_actions_are_one_edit_each(self):
        self.fill(count=7)
        self.panel._set_status(0, "Done")

        def choose(cups, text):
            rows = [row for cup in cups for row in self.panel.rows_in(cup)]
            menu = self.panel.group_menu(rows, cups)
            next(action for action in menu.actions() if action.text() == text).trigger()

        full = self.panel.row_snapshot()
        choose([2, 5, 7], "Delete without Gap")
        self.assertEqual(self.cups(), {"A-1": 1, "A-3": 2, "A-4": 3, "A-7": 4})
        self.panel.undo_edit()
        self.assertEqual(self.panel.row_snapshot(), full)
        choose([1, 2, 3], "Skip 2 samples")
        self.assertEqual([row["status"] for row in self.panel.row_snapshot()][:4], ["Done", "Skipped", "Skipped", "Pending"])
        choose([1, 2, 3], "Measure 3 samples again")
        self.assertEqual({row["status"] for row in self.panel.row_snapshot()}, {"Pending"})
        choose([1, 2, 3], "Delete 3 samples")
        self.assertEqual(self.cups(), {"A-4": 4, "A-5": 5, "A-6": 7, "A-7": 8})
        self.busy = True
        menu = self.panel.group_menu([0, 1], [4, 5])
        self.assertFalse(any(action.isEnabled() for action in menu.actions() if action.text()))

    def test_several_list_lines_files_and_commands(self):
        for code in "ABC":
            self.fill(code, 2)
        self.panel.show_page(2)
        for index, row in enumerate(self.panel.record.rows):
            if row.sample in ("A-1", "B-2"):
                self.panel._commands.selectionModel().select(
                    self.panel._commands.model().index(index, 0), QtCore.QItemSelectionModel.SelectionFlag.Select
                    | QtCore.QItemSelectionModel.SelectionFlag.Rows)
        self.assertEqual(self.panel.delete_commands(), 2)
        self.panel.undo_edit()
        for row in (0, 3):
            self.panel._table.selectionModel().select(
                self.panel._table.model().index(row, 0), QtCore.QItemSelectionModel.SelectionFlag.Select
                | QtCore.QItemSelectionModel.SelectionFlag.Rows)
        self.assertEqual(self.panel.delete_rows(self.panel._selected_rows()), 2)
        self.assertEqual(set(self.cups()), {"A-2", "B-1", "C-1", "C-2"})
        self.files.table.selectRow(0)
        self.files.table.selectionModel().select(
            self.files.table.model().index(2, 0), QtCore.QItemSelectionModel.SelectionFlag.Select
            | QtCore.QItemSelectionModel.SelectionFlag.Rows)
        self.files._row_clicked(2, 0)
        self.assertEqual(len(self.files.table.selectionModel().selectedRows()), 2)
        with self.answer(0) as asked:
            self.files.remove_button.click()
        self.assertEqual(asked.call_count, 1)
        self.assertEqual((set(self.cups()), len(self.files.registered())), ({"B-1"}, 1))

    def test_any_order_of_edits_keeps_one_cup_per_sample(self):
        paths = [self.register(code, count) for code, count in (("A", 5), ("B", 4), ("C", 6))]
        Code = QtWidgets.QDialog.DialogCode
        self.enterContext(patch.object(QtWidgets.QMessageBox, "warning", return_value=None))
        for seed in range(6):
            dice = random.Random(seed)
            self.panel.load_rows([])
            with (patch.object(self.panel, "_choose", side_effect=lambda *_: dice.choice((-1, 0, 0, 1))),
                  patch.object(SamplePicker, "exec", side_effect=lambda: dice.choice((Code.Accepted, Code.Rejected))),
                  patch.object(SamplePicker, "chosen", lambda dialog: dice.choice([*dialog._samples, None]))):
                for step in range(60):
                    cup, kind = dice.randint(1, 12), dice.randrange(9)
                    if kind == 0:
                        self.panel._source_box.setCurrentIndex(dice.randrange(self.panel._source_box.count()))
                        self.panel._first_spin.setValue(cup)
                        self.panel.add_to_list()
                    elif kind == 1:
                        self.panel._order_radios[dice.randrange(2)].setChecked(True)
                    elif kind == 2:
                        self.panel.empty_cup(cup)
                    elif kind in (3, 4):
                        self.panel.delete_without_gap(*dice.sample(range(1, 13), dice.randint(1, 4)))
                        self.panel.mark_rows([dice.randrange(12)], dice.choice(("Skipped", "Pending", "Done")))
                    elif kind == 5:
                        self.panel.insert_sample(cup) if cup != 6 else None
                    elif kind == 6:
                        self.panel.undo_edit()
                    elif kind == 7 and step % 3 == 0:
                        self.panel.delete_next(cup)
                    elif kind == 8:
                        self.files.open_file(dice.choice(paths))
                        self.files.blocks.setValue(dice.randint(1, 3))
                        self.files.add_to_registry()
                    self.app.processEvents()
                    rows = self.panel.row_snapshot()
                    cups = [row["position"] for row in rows]
                    self.assertEqual(len(set(cups)), len(cups), (seed, step, kind))
                    self.assertEqual(len({row["sample_name"] for row in rows}), len(rows), (seed, step, kind))
                    self.assertFalse(any(self.panel._grid.text_at(6) != "----------" or row["position"] == "A6" for row in rows))
                    samples, errors = _read_queue_rows(self.panel._table)
                    self.assertEqual(errors, [])
                    if samples:
                        compile_queue(samples, QueueOptions(), strict=True)


if __name__ == "__main__":
    unittest.main()
