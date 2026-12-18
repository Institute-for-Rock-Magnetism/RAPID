import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.app import MainWindow
from rapid_main.config import AppConfig
from rapid_main.dialogs.about import AboutDialog
from rapid_main.dialogs.irm_arm import IrmArmDialog
from rapid_main.dialogs.startup_guide import StartupGuideDialog
from rapid_main.dialogs.susceptibility import SusceptibilityDialog
from rapid_main.dialogs.webcam_dialog import WebcamDialog
from rapid_main.glass_theme import apply_main_glass_theme
from rapidpy_common.glass import apply_glassmorphism_theme


_CHILD = "RAPID_COMPACT_LAYOUT_CHILD"


class CompactLayoutInItsOwnProcess(unittest.TestCase):
    """The glass theme changes the whole application for good, so these checks run apart."""

    def test_compact_layout(self):
        if os.environ.get(_CHILD):
            self.skipTest("already the child process")
        from hardware_guard import run_guarded_python
        env = dict(os.environ, **{_CHILD: "1"}, PYTHONPATH=os.pathsep.join(sys.path))
        done = run_guarded_python(["-m", "unittest", "-q", Path(__file__).stem], env=env,
                                  cwd=str(Path(__file__).parent), capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])
        self.assertIn("Ran 3 tests", done.stderr)


@unittest.skipUnless(os.environ.get(_CHILD), "runs in its own process")
class CompactLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        # The theme changes the whole application; later tests in this process expect it untouched.
        style, palette, font = cls.app.style().name(), QtGui.QPalette(cls.app.palette()), QtGui.QFont(cls.app.font())
        cls.addClassCleanup(cls.app.setStyle, style)
        cls.addClassCleanup(cls.app.setPalette, palette)
        cls.addClassCleanup(cls.app.setFont, font)
        cls.addClassCleanup(cls.app.setStyleSheet, cls.app.styleSheet())
        had_guard = getattr(cls.app, "_rapidpy_window_guard", None) is not None
        apply_glassmorphism_theme(cls.app)
        apply_main_glass_theme(cls.app)
        if not had_guard:
            cls.addClassCleanup(cls._remove_window_guard)

    @classmethod
    def _remove_window_guard(cls):
        # The theme installs an app-wide guard that clamps windows to the screen.
        guard = getattr(cls.app, "_rapidpy_window_guard", None)
        if guard is not None:
            cls.app.removeEventFilter(guard)
            cls.app._rapidpy_window_guard = None

    def show_minimum(self, window):
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.hide)
        window.show()
        self.app.processEvents()
        window.resize(window.minimumSize())
        self.app.processEvents()

    def test_main_window_keeps_room_for_each_page(self):
        config = AppConfig()
        config.general.nocomm = True
        with patch.object(AppConfig, "load", return_value=config):
            window = MainWindow()
            self.show_minimum(window)
            window._stack.set_classic(True)
            for index in range(6):
                with self.subTest(page=index):
                    window._stack.setCurrentIndex(index)
                    self.app.processEvents()
                    self.assertGreaterEqual(window._stack.width(), 400)

    def test_dialogs_keep_buttons_and_labels_readable(self):
        for dialog in (AboutDialog, StartupGuideDialog, IrmArmDialog, SusceptibilityDialog, WebcamDialog):
            with self.subTest(dialog=dialog.__name__):
                window = dialog()
                self.show_minimum(window)
                for button in window.findChildren(QtWidgets.QPushButton):
                    if button.isVisible() and button.text():
                        self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(
                            button.text().replace("&", "")), button.text())
                for label in window.findChildren(QtWidgets.QLabel):
                    if not label.isVisible() or not label.text() or label.textFormat() == QtCore.Qt.RichText:
                        continue
                    if label.sizePolicy().horizontalPolicy() == QtWidgets.QSizePolicy.Ignored:
                        continue
                    if label.wordWrap():
                        self.assertGreaterEqual(label.height() + 2, label.heightForWidth(label.width()), label.text())
                    else:
                        self.assertGreaterEqual(label.width() + 1, label.fontMetrics().horizontalAdvance(
                            label.text()), label.text())
