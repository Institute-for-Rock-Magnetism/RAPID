import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from rapid_main.dialogs.shutdown_procedure import ShutdownProcedure

STATE = {"started_at": "2026-12-22T21:01:30+00:00"}


class ShutdownProcedureTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def dialog(self, **options):
        dialog = ShutdownProcedure(None, STATE, **options)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_shutdown_needs_every_check(self):
        dialog = self.dialog()
        for check in dialog.checks:
            self.assertFalse(dialog.shutdown_button.isEnabled())
            check.setChecked(True)
        self.assertTrue(dialog.shutdown_button.isEnabled())
        self.assertEqual(dialog.choice, "cancel")
        dialog.shutdown_button.click()
        self.assertEqual(dialog.choice, "shutdown")

    def test_quitting_can_leave_the_station_as_it_is(self):
        self.assertIsNone(self.dialog().leave_button)
        dialog = self.dialog(quitting=True)
        dialog.leave_button.click()
        self.assertEqual(dialog.choice, "leave")

    def test_without_an_operator_only_quitting_is_possible(self):
        dialog = self.dialog(quitting=True, blocked="Sign in first.")
        self.assertFalse(any(check.isEnabled() for check in dialog.checks))
        self.assertFalse(dialog.shutdown_button.isEnabled())
        self.assertTrue(dialog.leave_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
