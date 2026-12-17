"""The packaged smoke check's data checks, run from source so they keep up with the file formats."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from PySide6 import QtWidgets

from rapid_main.release_smoke import _check_data_review_projection, _check_measurement_archive


class ReleaseSmokeDataTests(unittest.TestCase):
    def test_archive_and_projection_checks_pass(self) -> None:
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            self.assertTrue(_check_measurement_archive(Path(directory)))
            self.assertTrue(_check_data_review_projection(Path(directory)))


if __name__ == "__main__":
    unittest.main()
