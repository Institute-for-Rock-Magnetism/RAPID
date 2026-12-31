"""VB6's loading order on the Sample Queue page: SAM file, registry, changer, start."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from rapid_main.io.sample_index import find_sample_codes, read_sample_site
from rapid_main.offline_profile import offline_profile
from rapid_main.panels.sample_loading import LoadingHost, SamFilePage, next_position
from rapid_main.queue_station import QueueStationGeometry
from rapid_main.sample_index_registry import IndexQueueDefaults, read_registered_indexes

TRAY = QueueStationGeometry("Test tray", True, 1, 100, 46, 1.0)


def write_set(folder: Path, code: str, count: int, *, site: str = " 44.1 -103.5   8.2") -> Path:
    path = folder / code / f"{code}.sam"
    path.parent.mkdir(parents=True)
    names = "\n".join(f"{code}-{number:02}" for number in range(1, count + 1))
    path.write_text(f"CIT\n{code} locality\n{site}\n{names}\n", encoding="ascii")
    return path.resolve()


class SamFilePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.data = self.folder / "data"
        self.first = write_set(self.data, "BH12", 8)
        self.second = write_set(self.data, "KL07", 5)
        (self.data / "notes").mkdir()
        self.settings = QtCore.QSettings(str(self.folder / "settings.ini"), QtCore.QSettings.Format.IniFormat)
        self.sequence = ()
        self.simulated = True
        self.page = SamFilePage(LoadingHost(
            settings=self.settings, data_dir=lambda: str(self.data), sequence=lambda: self.sequence,
            simulated=lambda: self.simulated))
        self.addCleanup(self.page.deleteLater)
        self.page.refresh_registry()
        self.page.start()

    def registered(self):
        return read_registered_indexes(self.settings)[0]

    def test_folder_lists_sample_codes_and_opens_the_first_with_vb6_defaults(self):
        self.assertEqual(find_sample_codes(self.data), [self.first, self.second])
        self.assertEqual([self.page.code_box.itemText(row) for row in range(2)], ["BH12", "KL07"])
        self.assertEqual(self.page.code_box.currentText(), "BH12")
        for text in ("BH12 locality", "8 samples: BH12-01 to BH12-08", "Latitude 44.1", "Longitude -103.5", "8.2"):
            self.assertIn(text, self.page.info.text())
        self.assertEqual(self.page.form_settings(), IndexQueueDefaults("NRM", True, True, 1))

    def test_a_sam_file_can_have_another_name_than_its_folder(self):
        other = self.data / "Trip 2026" / "north.sam"
        other.parent.mkdir()
        other.write_text("CIT\nNorth\n44.97399 -93.23277   0.5\nN-1\n", encoding="ascii")
        top = self.data / "loose.SAM"
        top.write_text("L-1\n", encoding="ascii")
        self.page.set_folder(self.data)
        self.assertEqual(find_sample_codes(self.data), [self.first, self.second, top, other])
        self.assertEqual(self.page.code_box.itemText(3), "north  (in Trip 2026)")
        self.page.code_box.activated.emit(3)
        for text in ("1 sample: N-1", "44.97399", "-93.23277", "0.5"):
            self.assertIn(text, self.page.info.text())
        self.page.set_folder(other.parent)
        self.assertEqual(self.page.code_box.count(), 1, "the file's own folder can be chosen too")

    def browse(self, chosen):
        button = next(button for button in self.page.findChildren(QtWidgets.QPushButton)
                      if button.text() == "Browse…")
        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(chosen), "")) as dialog:
            button.click()
        return dialog.call_args.args

    def test_browse_chooses_the_sam_file_as_in_vb6(self):
        trip = self.folder / "trip"
        write_set(trip, "AA01", 2)
        chosen = write_set(trip, "ZZ09", 3)
        _parent, _title, start, filters = self.browse(chosen)
        self.assertEqual(start, str(self.data))
        self.assertTrue(filters.split(";;")[0].endswith("(*.sam)"), "the dialog shows .sam files first")
        self.assertEqual(self.page.folder_edit.text(), str(trip), "VB6 showed the folder above ZZ09")
        self.assertEqual([self.page.code_box.itemText(row) for row in range(2)], ["AA01", "ZZ09"])
        self.assertEqual(self.page.code_box.currentText(), "ZZ09")
        self.assertIn("3 samples: ZZ09-01", self.page.info.text())
        self.page.add_button.click()
        self.assertEqual(list(self.registered()), [chosen])
        self.browse("")
        self.assertEqual(self.page.code_box.currentText(), "ZZ09", "Cancel changes nothing")

    def test_browse_opens_files_that_do_not_match_their_folder(self):
        loose = self.data / "notes" / "north.sam"
        loose.write_text("N-1\n", encoding="ascii")
        self.browse(loose)
        self.assertEqual(self.page.folder_edit.text(), str(loose.parent))
        self.assertIn("1 sample: N-1", self.page.info.text())
        table = self.folder / "lists" / "core.csv"
        table.parent.mkdir()
        table.write_text("Sample name\nC-1\nC-2\n", encoding="ascii")
        self.browse(table)
        self.assertIn("2 samples: C-1 to C-2", self.page.info.text())
        self.assertTrue(self.page.add_button.isEnabled())
        self.assertNotIn("No .sam files", self.page.status.text())

    def test_add_to_registry_keeps_order_and_a_click_restores_the_settings(self):
        self.page.open_file(self.second)
        self.page.up.setChecked(False)
        self.page.blocks.setValue(3)
        self.page.add_button.click()
        self.page.open_file(self.first)
        self.assertEqual(self.page.blocks.value(), 3, "VB6 kept the last settings for the next file")
        self.page.up.setChecked(True)
        self.page.blocks.setValue(1)
        self.page.add_button.click()
        # Loading order, not alphabetical order: [All] fills the changer this way.
        self.assertEqual(list(self.registered().items()), [
            (self.second, IndexQueueDefaults("NRM", False, False, 3)),
            (self.first, IndexQueueDefaults("NRM", True, True, 1))])
        self.assertEqual([self.page.table.item(0, column).text() for column in range(5)],
                         ["KL07", "NRM", "Down", "3", "5"])
        self.assertFalse(self.page.add_button.isEnabled(), "nothing changed since it was added")
        self.page.table.cellClicked.emit(0, 0)
        self.assertEqual(self.page.code_box.currentText(), "KL07")
        self.assertEqual((self.page.up.isChecked(), self.page.down.isChecked(), self.page.blocks.value()),
                         (False, True, 3))
        self.page.remove_button.click()
        self.assertEqual(list(self.registered()), [self.first])

    def test_directions_follow_vb6_rules(self):
        page = self.page
        page.already_up.setChecked(True)
        self.assertFalse(page.up.isChecked())
        self.assertEqual(page.form_settings(), IndexQueueDefaults("NRM", False, True, 1))
        page.up.setChecked(True)
        self.assertFalse(page.already_up.isChecked())
        page.up.setChecked(False)
        page.down.setChecked(False)
        with self.assertRaisesRegex(ValueError, "direction"):
            page.form_settings()
        self.assertFalse(page.add_button.isEnabled())

    def test_af_and_rockmag_take_their_levels_from_the_sequence(self):
        page = self.page
        page.type_buttons["AF"].click()
        with self.assertRaisesRegex(ValueError, "levels"):
            page.form_settings()
        self.sequence = ("NRM", "AF5", "AF10")
        page.sequence_changed()
        self.assertFalse(page.down.isChecked(), "a sequence runs in one direction")
        page.add_button.click()
        saved = IndexQueueDefaults("NRM → AF5 → AF10", True, False, 1)
        self.assertEqual(self.registered()[self.first], saved)
        self.sequence = ("IRM100G",)
        page.sequence_changed()
        self.assertEqual(page.form_settings(), saved, "a later sequence must not change a registered file")
        page.type_buttons["AF"].click()
        with self.assertRaisesRegex(ValueError, "Rockmag"):
            page.form_settings()
        page.type_buttons["Rockmag"].click()
        self.assertEqual(page.form_settings().treatment, "IRM100G")

    def test_levels_labels_and_susceptibility(self):
        page = self.page
        page.type_buttons["TT"].click()
        with self.assertRaisesRegex(ValueError, "temperature"):
            page.form_settings()
        page.level.setValue(250)
        self.assertEqual(page.form_settings().treatment, "TT250")
        page.add_button.click()
        page.type_buttons["NRM"].click()
        page.open_file(self.first)
        self.assertEqual((page.current_type(), page.level.value()), ("TT", 250))
        page.type_buttons["Other"].click()
        with self.assertRaisesRegex(ValueError, "label"):
            page.form_settings()
        page.other.setText("ZF1")
        page.susceptibility.setChecked(True)
        with self.assertRaisesRegex(ValueError, "one direction"):
            page.form_settings()
        page.down.setChecked(False)
        self.assertEqual(page.form_settings().treatment, "ZF1 → SUSC")

    def test_real_instrument_offers_only_steps_it_can_measure(self):
        self.page.type_buttons["MW"].click()
        self.simulated = False
        self.page.refresh_mode()
        self.assertEqual(self.page.current_type(), "NRM")
        self.assertEqual([name for name, button in self.page.type_buttons.items() if button.isEnabled()],
                         ["NRM", "AF", "TT", "Rockmag"])

    def test_bad_files_and_folders_are_explained(self):
        broken = self.data / "BAD" / "BAD.sam"
        broken.parent.mkdir()
        broken.write_text("A\na\n", encoding="ascii")
        self.assertFalse(self.page.open_file(broken))
        self.assertIn("duplicate", self.page.status.text())
        self.assertFalse(self.page.add_button.isEnabled())
        self.page.set_folder(self.folder / "absent")
        self.assertIn("Couldn't open this folder", self.page.status.text())
        self.page.set_folder(self.data / "notes")
        self.assertIn("No .sam files here", self.page.status.text())

    def test_missing_registered_file_is_marked(self):
        self.page.add_button.click()
        self.first.unlink()
        self.page.refresh_registry()
        self.assertEqual(self.page.table.item(0, 4).text(), "Missing")

    def test_plain_list_has_no_site(self):
        plain = self.data / "plain.sam"
        plain.write_text("S1\nS2\n", encoding="ascii")
        self.assertEqual(read_sample_site(plain).locality, "")


class NextPositionTests(unittest.TestCase):
    def test_next_cup_follows_the_list_and_skips_the_hole(self):
        self.assertEqual(next_position(TRAY, (), ascending=True), 1)
        self.assertEqual(next_position(TRAY, (), ascending=False), 100)
        self.assertEqual(next_position(TRAY, (3, 45), ascending=True), 47)
        self.assertEqual(next_position(TRAY, (47, 60), ascending=False), 45)
        self.assertIsNone(next_position(TRAY, (100,), ascending=True))


class ChangerPageTests(unittest.TestCase):
    def setUp(self):
        from rapid_main.app import MainWindow

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        config = self.enterContext(offline_profile(self.folder))
        self.data = self.folder / "samples"
        self.first, self.second = write_set(self.data, "BH12", 8), write_set(self.data, "KL07", 5)
        config.general.data_dir = str(self.data)
        config.save()
        self.window = MainWindow()
        self.queue = self.window._sample_queue
        self.addCleanup(self._close)

    def _close(self):
        self.window._shutdown_cleanup_requested = True
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def settle(self):
        for _ in range(5):
            self.app.processEvents()

    def test_load_register_fill_and_start(self):
        queue, files = self.queue, self.queue.files
        self.assertFalse(queue._run_btn.isEnabled())
        self.window._open_sample_loading()
        files.start()
        files.add_button.click()
        files.open_file(self.second)
        files.up.setChecked(False)
        files.add_button.click()
        files.next_button.click()
        self.assertEqual(queue._pages.currentIndex(), 1)
        self.assertEqual(queue._source_box.currentText(), "[All]")
        queue._first_spin.setValue(40)
        queue._add_list_btn.click()
        rows = queue.row_snapshot()
        # Eight from BH12, then KL07, stepping over the open hole at 46.
        self.assertEqual([row["position"] for row in rows],
                         [f"A{cup}" for cup in (40, 41, 42, 43, 44, 45, 47, 48, 49, 50, 51, 52, 53)])
        self.assertEqual([(row["orientation"], row["both_sides"]) for row in (rows[0], rows[-1])],
                         [("Up", "Yes"), ("Down", "No")])
        self.settle()
        self.assertFalse(queue._add_list_btn.isEnabled(), "both files are in the list")
        self.assertEqual(self.window._instrument_panel._stage_map._cups[40], ("BH12-01", "Pending"))
        with patch.object(self.window, "request_queue_run") as start:
            queue._run_btn.click()
        samples, options = start.call_args.args
        self.assertEqual([sample.hole for sample in samples][:2], [40, 41])
        self.assertEqual(options.samples_between_holder, 10)

    def test_a_file_that_does_not_fit_adds_nothing(self):
        self.queue.files.start()
        self.queue.files.add_button.click()
        self.queue.show_page(1)
        self.queue._first_spin.setValue(96)
        with patch.object(self.queue, "_choose", return_value=-1) as choose:
            self.assertFalse(self.queue.add_to_list())
        self.assertIn("3 samples won't fit", choose.call_args.args[1])
        self.assertEqual(self.queue.row_snapshot(), [])

    def test_clearing_the_registry_also_clears_the_list_after_asking(self):
        self.queue.files.start()
        self.queue.files.add_button.click()
        self.queue.show_page(1)
        self.assertTrue(self.queue.add_to_list())
        Answer = QtWidgets.QMessageBox.StandardButton
        with patch.object(QtWidgets.QMessageBox, "question", return_value=Answer.No):
            self.queue.files.clear_button.click()
        self.assertEqual(len(self.queue.row_snapshot()), 8)
        with patch.object(QtWidgets.QMessageBox, "question", return_value=Answer.Yes):
            self.queue.files.clear_button.click()
        self.assertEqual((self.queue.row_snapshot(), self.queue.files.registered()), ([], {}))

    def test_interrupted_samples_ask_for_a_decision(self):
        self.queue.add_sample(position="A1", name="S1")
        self.queue._set_status(0, "Interrupted")
        self.settle()
        self.assertFalse(self.queue._recovery_note.isHidden())
        self.assertEqual(self.queue.apply_interrupted_recovery("rerun"), 1)
        self.settle()
        self.assertTrue(self.queue._recovery_note.isHidden())

    def test_list_is_locked_while_the_station_is_busy(self):
        self.queue.files.start()
        self.queue.files.add_button.click()
        with (patch.object(self.window, "_has_active_automation", return_value=True),
              self.assertRaisesRegex(ValueError, "Wait for the run")):
            self.window._place_files([], 1, ascending=True)


if __name__ == "__main__":
    unittest.main()
