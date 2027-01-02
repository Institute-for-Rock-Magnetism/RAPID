"""Data folder sync against local git repositories standing in for GitHub."""
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6 import QtTest, QtWidgets

from rapid_main import data_sync
from rapid_main.data_sync import DataSync, DataSyncError, SyncSettings, read_settings, sync, write_settings
from rapid_main.dialogs.data_sync import DataSyncDialog
from rapidpy_common.paths import absolute_io_path


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class DataSyncTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))).resolve()
        # The operator's own git settings stay out of the test, and the test out of theirs.
        (self.root / "gitconfig").write_text(
            "[user]\n name = Test\n email = test@example.invalid\n[init]\n defaultBranch = main\n", encoding="ascii")
        keep = data_sync._git

        def isolated(folder, *args, **kwargs):
            with patch.dict(os.environ, HOME=str(self.root), USERPROFILE=str(self.root), XDG_CONFIG_HOME=str(self.root)):
                return keep(folder, *args, **kwargs)
        (self.root / "gitconfig").rename(self.root / ".gitconfig")
        self.enterContext(patch.object(data_sync, "_git", isolated))
        self.hub, self.station, self.other = (self.root / name for name in ("hub.git", "station", "other"))
        self.git(self.root, "init", "--quiet", "--bare", str(self.hub))
        for folder in (self.station, self.other):
            self.git(self.root, "clone", "--quiet", str(self.hub), str(folder))
        (self.station / "README.md").write_text("data", encoding="ascii")
        sync(self.station)

    def git(self, folder, *args):
        return data_sync._git(folder, *args).stdout

    def wait(self, predicate):
        # A sync runs several git commands on a thread; a busy build machine can take a while.
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if predicate():
                return
            QtTest.QTest.qWait(20)
        self.fail("timed out")

    def test_new_files_are_sent_and_files_from_github_arrive(self):
        survey = self.station / "tray_surveys/one/cups.csv"
        survey.parent.mkdir(parents=True)
        survey.write_bytes(b"cup\r\n1\r\n")
        self.assertIn("1 file saved", sync(self.station))
        sync(self.other)
        self.assertEqual((self.other / "tray_surveys/one/cups.csv").read_bytes().split(), [b"cup", b"1"])
        (self.other / "note.txt").write_text("from elsewhere", encoding="ascii")
        sync(self.other)
        (self.station / "more.txt").write_text("x", encoding="ascii")  # both sides moved on
        self.assertIn("1 file saved, 1 file received", sync(self.station))
        self.assertTrue((self.station / "note.txt").exists())
        self.assertEqual(self.git(self.station, "rev-parse", "HEAD"), self.git(self.hub, "rev-parse", "main"))
        self.assertNotIn(":", sync(self.station).split("at ")[1][5:], "nothing new to report")

    def test_files_with_paths_over_260_characters_are_sent(self):
        name = "/".join(("records", "a" * 100, "b" * 100, "c" * 60, "00000-captured.json"))
        for folder in (self.station, self.other):
            self.addCleanup(shutil.rmtree, absolute_io_path(folder / "records"), ignore_errors=True)
        source = absolute_io_path(self.station / name)
        source.parent.mkdir(parents=True)
        source.write_bytes(b"{}")
        self.assertIn("1 file saved", sync(self.station))
        self.assertIn(name, self.git(self.hub, "ls-tree", "-r", "--name-only", "main").splitlines())
        sync(self.other)
        self.assertEqual(absolute_io_path(self.other / name).read_bytes(), b"{}")
        # Git outside Windows never skips long paths, so check the setting itself too.
        self.assertEqual(self.git(self.station, "config", "core.longpaths"), "true")
        large = source.with_name("large.json")
        large.write_bytes(b"12345")
        with patch.object(data_sync, "_LARGEST_FILE", 4):
            self.assertIn("large.json", sync(self.station).split("left out: ")[1])

    def test_a_conflict_sends_nothing_and_leaves_both_versions_alone(self):
        sync(self.other)
        for folder, text in ((self.other, "theirs"), (self.station, "ours")):
            (folder / "README.md").write_text(text, encoding="ascii")
        sync(self.other)
        before = self.git(self.hub, "rev-parse", "main")
        with self.assertRaisesRegex(DataSyncError, "same file changed"):
            sync(self.station)
        self.assertEqual((self.station / "README.md").read_text(encoding="ascii"), "ours")
        self.assertEqual(self.git(self.hub, "rev-parse", "main"), before)
        self.assertEqual(self.git(self.station, "status", "--porcelain"), "")

    def test_offline_keeps_the_commit_and_sends_it_next_time(self):
        away = self.hub.rename(self.root / "away.git")
        (self.station / "new.txt").write_text("x", encoding="ascii")
        with self.assertRaisesRegex(DataSyncError, "saved on this PC"):
            sync(self.station)
        self.assertEqual(self.git(self.station, "status", "--porcelain"), "")
        away.rename(self.hub)
        sync(self.station)
        self.assertEqual(self.git(self.station, "rev-parse", "HEAD"), self.git(self.hub, "rev-parse", "main"))

    def test_a_file_too_large_for_github_is_named_and_left_out(self):
        (self.station / "big [1].bin").write_bytes(b"0" * 50)
        (self.station / "small.txt").write_bytes(b"0")
        with patch.object(data_sync, "_LARGEST_FILE", 40):
            self.assertIn("big [1].bin", sync(self.station))
        self.assertIn("small.txt", self.git(self.station, "ls-files"))
        self.assertNotIn("big", self.git(self.station, "ls-files"))

    def test_only_the_data_folders_own_repository_is_synced(self):
        inside = self.station / "plain"
        inside.mkdir()
        with self.assertRaisesRegex(DataSyncError, "isn't a git repository"):
            sync(inside)
        self.assertEqual(read_settings(inside), SyncSettings())

    def test_nothing_is_synced_until_a_data_folder_is_chosen(self):
        timed = DataSync(lambda: "", lambda: False)
        self.addCleanup(timed.deleteLater)
        with patch.object(timed, "start") as start:
            timed.tick()
        start.assert_not_called()
        dialog = DataSyncDialog(None, timed, busy=lambda: False)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("Settings", dialog.status.text())
        self.assertFalse(dialog.enabled.isEnabled() or dialog.now.isEnabled())

    def test_the_schedule_is_kept_waits_for_the_instrument_and_repeats(self):
        write_settings(self.station, SyncSettings(True, 10))
        self.assertEqual(read_settings(self.station), SyncSettings(True, 10))
        now, busy, started = [0.0], [True], []
        timed = DataSync(lambda: self.station, lambda: busy[0], clock=lambda: now[0])
        self.addCleanup(timed.deleteLater)
        begin = timed.start
        with patch.object(timed, "start", side_effect=lambda: (started.append(now[0]), setattr(timed, "_last", now[0]))):
            timed.tick()
            self.assertEqual(started, [], "waits during a run")
            busy[0] = False
            for now[0] in (60.0, 120.0, 660.0):
                timed.tick()
            self.assertEqual(started, [60.0, 660.0])
            timed.change(SyncSettings(False, 10))
            now[0] = 9999.0
            timed.tick()
            self.assertEqual(len(started), 2, "switched off")
        done = []
        timed.finished.connect(lambda *result: done.append(result))
        begin()
        self.wait(lambda: done)
        self.assertTrue(done[0][0], done[0][1])

    def test_the_window_changes_the_schedule_and_syncs_on_request(self):
        timed, busy = DataSync(lambda: self.station, lambda: False), [True]
        dialog = DataSyncDialog(None, timed, busy=lambda: busy[0])
        self.addCleanup(timed.deleteLater)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.minutes.isEnabled())
        dialog.enabled.setChecked(True)
        dialog.minutes.setValue(45)
        self.assertEqual(read_settings(self.station), SyncSettings(True, 45))
        dialog.now.click()
        self.assertIn("busy", dialog.status.text())
        busy[0] = False
        dialog.now.click()
        self.assertEqual(dialog.status.text(), "Syncing…")
        self.wait(lambda: not timed.running and dialog.now.isEnabled())
        self.assertIn("Data synced", dialog.status.text())


if __name__ == "__main__":
    unittest.main()
