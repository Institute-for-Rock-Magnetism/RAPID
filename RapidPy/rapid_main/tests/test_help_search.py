import gc
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtTest, QtWidgets
import shiboken6

from rapid_main.app import MainWindow
from rapid_main.config import AppConfig
from rapid_main.dialogs.help_search import (
    HelpSearchDialog, SearchEntry, find, guide_path, guide_sections, menu_entries,
)


class HelpSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        config = AppConfig()
        config.general.nocomm = True
        with patch('rapid_main.app.AppConfig.load', return_value=config):
            cls.window = MainWindow()
        cls.entries = cls.window._help_entries()

    @classmethod
    def tearDownClass(cls):
        cls.window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        cls.app.processEvents()

    def titles(self, text, count=5):
        return [entry.title for entry in find(text, self.entries)[:count]]

    def test_operator_words_find_the_right_place(self):
        for text, expected in (('tray survey', 'Tray Survey…'), ('height survey', 'SQUID Height Survey…'),
                               ('rock chip', 'Check the SQUID measurement height'), ('dc mot', 'DC Motors'),
                               ('github', 'Data Sync…'), ('camera', 'Webcam Monitor'), ('frmVacuum', 'Diagnostics → Vacuum'),
                               ('error log', 'Open Error Log Folder'), ('vacum', 'Vacuum')):
            with self.subTest(text):
                self.assertIn(expected, self.titles(text))

    def test_every_menu_command_is_found_by_its_own_name(self):
        for entry in menu_entries(self.window.menuBar()):
            if entry.title == 'Search RAPID…':
                continue
            with self.subTest(entry.title):
                self.assertIn(entry.title, self.titles(entry.title, 8))

    def test_settings_are_revealed_on_their_tab(self):
        entry = next(e for e in find('approved by', self.entries) if e.kind == 'Setting' and 'Vacuum' in e.where)
        entry.open()
        self.app.processEvents()
        tabs = self.window._settings_panel._tabs
        self.assertEqual(tabs.tabText(tabs.currentIndex()), 'Vacuum')

    def test_opening_a_button_result_never_presses_it(self):
        panel = self.window._calibration_panel
        panel.set_procedure('squid_height')
        with patch.object(panel, '_rod_scan_provider') as provider:
            entry = next(e for e in self.window._help_entries() if e.title == 'Start Survey')
            entry.open()
            self.app.processEvents()
            provider.assert_not_called()

    def test_flow_commands_open_their_menu_instead_of_running(self):
        bar = QtWidgets.QMenuBar()
        slot = Mock()
        bar.addMenu('F&low').addAction('&Running / Resume', slot)
        entry, = menu_entries(bar)
        with patch.object(QtWidgets.QMenu, 'popup') as popup:
            entry.open()
        popup.assert_called_once()
        slot.assert_not_called()

    def test_keyboard_opens_the_first_available_result(self):
        opened = []
        dialog = HelpSearchDialog(None, [SearchEntry('Alpha one', 'Command', 'View', lambda: opened.append('one'), enabled=False),
                                         SearchEntry('Alpha two', 'Command', 'View', lambda: opened.append('two')),
                                         SearchEntry('Alpha three', 'Command', 'View', lambda: opened.append('three'))])
        dialog.show()
        QtTest.QTest.keyClicks(dialog.search, 'alpha')
        QtTest.QTest.keyClick(dialog.search, QtCore.Qt.Key.Key_Down)
        QtTest.QTest.keyClick(dialog.search, QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(opened, ['three'])

    def test_searching_leaves_the_app_menus_alive(self):
        for _ in range(3):
            self.window._help_entries()
            gc.collect()
        self.assertTrue(shiboken6.isValid(self.window._diagnostics_menu))
        self.assertIn('DC &Motors', [a.text() for a in self.window._diagnostics_menu.actions()])

    def test_typing_continues_after_the_letter_from_the_menu(self):
        dialog = HelpSearchDialog(None, self.entries, 'v')
        dialog.show()
        for _ in range(3):
            self.app.processEvents()
        QtTest.QTest.keyClicks(dialog.search, 'ac')
        self.assertEqual(dialog.search.text(), 'vac')
        dialog.close()

    def test_nothing_found_says_so(self):
        self.assertEqual(find('zzqqxx', self.entries), [])
        self.assertEqual(find('   ', self.entries), [])

    def test_typing_in_the_help_menu_opens_the_search(self):
        with patch('rapid_main.app.HelpSearchDialog') as dialog:
            field = self.window._help_field.field
            field.textEdited.emit('v')
            for _ in range(5):
                self.app.processEvents()
        self.assertEqual(dialog.call_args.args[2], 'v')

    def test_guide_is_present_and_split_by_heading(self):
        self.assertIn('Search for anything', dict(guide_sections(guide_path())))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, 'guide.md')
            path.write_text('# A\n## B\ntext\n```\n# not a heading\n```\n## C\nmore\n')
            self.assertEqual([title for title, _ in guide_sections(path)], ['B', 'C'])
            self.assertEqual(guide_sections(Path(directory, 'none.md')), [])


if __name__ == '__main__':
    unittest.main()
