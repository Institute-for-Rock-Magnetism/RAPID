from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rapid_main.calibration_archive import new_run_folder, run_folders


class CalibrationArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_runs_are_sorted_by_kind_and_month(self) -> None:
        started = datetime(2026, 12, 18, 9, 42, 52, tzinfo=timezone(timedelta(hours=-6)))
        folder = new_run_folder(self.root, 'tray_survey', started)
        local = started.astimezone()
        self.assertEqual(folder.parent, self.root / 'calibration' / 'tray_survey' / local.strftime('%Y-%m'))
        self.assertEqual(folder.name, 'tray-survey-' + local.strftime('%Y%m%d-%H%M%S'))
        self.assertTrue((self.root / 'calibration' / 'README.md').is_file())

    def test_two_runs_in_one_second_get_their_own_folders(self) -> None:
        started = datetime(2026, 12, 18, 10, 0, 0)
        first = new_run_folder(self.root, 'xy_alignment', started)
        second = new_run_folder(self.root, 'xy_alignment', started)
        self.assertNotEqual(first, second)
        self.assertEqual(second.name, first.name + '-2')

    def test_history_lists_new_and_pre_4_1_4_surveys_newest_first(self) -> None:
        old = self.root / 'tray_surveys' / 'tray-survey-20261218-094252'
        old.mkdir(parents=True)
        new = new_run_folder(self.root, 'tray_survey', datetime(2026, 12, 19, 8, 0, 0))
        new_run_folder(self.root, 'xy_alignment', datetime(2026, 12, 20, 8, 0, 0))
        self.assertEqual(run_folders(self.root, 'tray_survey'), [new, old])

    def test_unknown_kinds_are_refused(self) -> None:
        with self.assertRaises(KeyError):
            new_run_folder(self.root, 'everything', datetime(2026, 12, 18))


if __name__ == '__main__':
    unittest.main()
