"""Raw setup on an isolated station with a fake ADwin and offscreen Qt."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import call, patch

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest

from adwin_comms.relay_wizard import RelayRows, RelayTestSession, RelayWiringSetup
from af_clip_test import app as clip
from af_tuner import app as tuner
from rapid_main.config import AfDemagConfig
from rapid_main.diagnostic_services import AfDemagBackendAdapter
from rapidpy_common.adwin_af import AdwinBoardConfig, AdwinError, WIRING_CHANGED
from rapidpy_common.af_diagnostic_safety import af_diagnostic_operation
from rapidpy_common.hardware_safety import HardwareSafetyError
from rapidpy_common.relay_wiring import RelayWiring, load_relay_wiring, save_relay_wiring
from tests.test_relay_wiring import FakeAdwin


class RawRelayTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, RAPID_STATION_DATA_DIR=folder,
                                     RAPID_SAFETY_STATE=str(Path(folder) / "safety.json")))
        self.enterContext(patch("rapidpy_common.adwin_af.time.sleep"))
        self.saved = RelayWiring(("af_common", "axial", "transverse", "irm", "unused", "unused"),
                                 active_low=(1, 3)).confirmed_in_tester("previous")
        save_relay_wiring(self.saved)
        self.fake = FakeAdwin(AdwinBoardConfig.for_station())
        self.fake.word = self.saved.safe_off_word
        self.ctrl = self.fake.controller
        self.session = RelayTestSession(self.ctrl, 1)
        self.addCleanup(self.session.close)
        self.rows = RelayRows(self.saved.roles, (False, True, False, True, None, None))

    def arm(self):
        self.session.start(amplifier_off=True, pulse_off=True)

    def test_raw_switch_releases_and_verifies_between_bits(self):
        self.arm()
        self.fake.dll.Set_Digout.assert_not_called()
        self.assertTrue(self.ctrl.last_safe_field_recovery["outputs_zero_confirmed"])
        with self.assertRaises(HardwareSafetyError), self.session.store.operation_lease():
            self.fail("Missing operation lease")
        self.session.raw(self.rows, 1, False)
        self.assertEqual(self.fake.word, 8)
        self.session.raw(self.rows, 5, True)
        self.assertEqual(self.session.readbacks, [(10, 10), (42, 42)])
        self.session.raw(self.rows, 5, False)
        self.assertEqual(self.fake.dll.Set_Digout.call_args_list, [call(w, 1) for w in (8, 10, 42, 10)])
        self.session.raw(replace(self.rows, observed_low=(False, False, True, True, None, None)))
        self.assertEqual(self.session.readbacks, [(12, 12)])
        self.session.close()
        self.assertEqual(self.fake.word, 10)
        self.assertEqual(self.ctrl.last_safe_field_recovery["relay_readback"], 10)
        self.assertIsNone(self.session.store.pending())

    def test_preconditions_before_writes(self):
        with self.assertRaisesRegex(AdwinError, "Arm"):
            self.session.raw(self.rows, 2, True)
        with self.assertRaisesRegex(AdwinError, "pulse"):
            self.session.start(amplifier_off=True, pulse_off=False)
        with self.session.store.operation_lease(), self.assertRaises(HardwareSafetyError):
            self.arm()
        self.fake.dll.Get_ADBPar.assert_not_called()
        self.fake.word = self.saved.irm_word
        with self.assertRaisesRegex(AdwinError, "IRM relay active"):
            self.arm()
        self.fake.word = 10
        self.fake.process_status[-99] = 1
        with self.assertRaisesRegex(AdwinError, "process 1"):
            self.arm()
        self.fake.process_status.clear()
        self.ctrl._dac_values = {1: 0, 2: .1}
        with self.assertRaisesRegex(AdwinError, "zero both DACs"):
            self.arm()
        self.session.store.begin("pulse", {}, {})
        with self.assertRaisesRegex(AdwinError, "unfinished"):
            self.arm()
        self.fake.dll.Set_Digout.assert_not_called()
        self.fake.dll.Set_DAC.assert_not_called()
        self.fake.dll.ADboot.assert_not_called()

    def test_learning_active_low_never_reasserts_the_old_low_level(self):
        self.arm()
        self.session.raw(self.rows, 2, True)
        changed = replace(self.rows, observed_low=(False, True, True, True, None, None))
        self.session.raw(changed, 4, True)
        self.assertEqual(self.session.readbacks, [(14, 14), (30, 30)])
        self.assertNotIn(call(10, 1), self.fake.dll.Set_Digout.call_args_list)

    def test_armed_session_rechecks_outputs_and_zero_acknowledgements(self):
        self.arm()
        self.fake.word = self.saved.irm_word
        with self.assertRaisesRegex(AdwinError, "IRM activity"):
            self.session.raw(self.rows, 4, True)
        self.fake.word = 10
        self.ctrl.set_dac(2, .1)
        with self.assertRaisesRegex(AdwinError, "zero both DACs"):
            self.session.raw(self.rows, 4, True)
        self.fake.dll.Set_Digout.assert_not_called()

    def test_mismatch_blocks_second_bit_and_logs_both_words(self):
        self.arm()
        self.session.raw(self.rows, 1, False)
        self.fake.dll.Get_Digout.side_effect = [8, 8, 10]
        with self.assertRaisesRegex(AdwinError, "mismatch.*10.*8"):
            self.session.raw(self.rows, 5, True)
        self.assertEqual(self.session.readbacks, [(10, 8)])
        self.assertNotIn(call(42, 1), self.fake.dll.Set_Digout.call_args_list)
        self.assertFalse(self.session.armed)

    def test_failed_publication_rolls_back_under_the_lease(self):
        proposal = replace(self.saved, active_low=(2,))
        self.session.start(amplifier_off=True, pulse_off=True, proposal=proposal)

        def fail_publish(wiring):
            self.assertEqual(self.ctrl.last_safe_field_recovery["relay_readback"], 4)
            with self.assertRaises(HardwareSafetyError), self.session.store.operation_lease():
                self.fail("Lease was released before publication")
            raise OSError("No space")

        with patch("adwin_comms.relay_wizard.save_relay_wiring", side_effect=fail_publish):
            with self.assertRaisesRegex(OSError, "No space"):
                self.session.commit(proposal, "Operator")
        self.assertEqual(self.ctrl.last_safe_field_recovery["relay_readback"], 10)
        self.assertEqual(load_relay_wiring(), self.saved)
        self.assertIsNone(self.session.store.pending())

    def test_failed_final_readback_keeps_original_file_and_pending_recovery(self):
        proposal = replace(self.saved, active_low=(2,))
        self.session.start(amplifier_off=True, pulse_off=True, proposal=proposal)
        self.fake.dll.Get_Digout.side_effect = lambda device: 0
        with self.assertRaisesRegex(HardwareSafetyError, "not verified"):
            self.session.commit(proposal, "Operator")
        self.assertIsNotNone(self.session.store.pending())
        self.assertEqual(load_relay_wiring(), self.saved)

    def test_unobserved_and_duplicate_coils_cannot_be_saved(self):
        with self.assertRaisesRegex(ValueError, "bits 1"):
            replace(self.rows, observed_low=(False, None, False, True, None, None)).proposal()
        with self.assertRaisesRegex(ValueError, "Transverse"):
            replace(self.rows, roles=("axial",) * 4 + ("unused", "unused")).proposal()

    def test_stale_connected_boards_reject_even_single_bit_and_dac_until_reload(self):
        boards = [tuner.ramp_board(tuner.BackendConfig()), clip.ramp_board(clip.BackendConfig()),
                  self.ctrl.board]
        self.fake.dll.ADTest_Version.return_value = 1
        adapter = AfDemagBackendAdapter(AfDemagConfig(), controller=self.ctrl)
        for changed in (replace(self.saved, roles=("af_common", "transverse", "axial", "irm", "unused", "unused")),
                        replace(self.saved, active_low=(2,))):
            save_relay_wiring(changed)
            for board in boards:
                fake = FakeAdwin(board)
                fake.word = 10
                for operation in (lambda: fake.controller.set_af_relays("axial"),
                                  lambda: fake.controller.set_digout(11), lambda: fake.controller.set_dac(1, .1)):
                    with self.assertRaisesRegex(AdwinError, WIRING_CHANGED):
                        operation()
                with self.assertRaisesRegex(ValueError, WIRING_CHANGED):
                    with af_diagnostic_operation(fake.controller, {"action": "capture"}):
                        self.fail("Stale board was admitted")
                fake.dll.Set_Digout.assert_not_called()
                fake.dll.Set_DAC.assert_not_called()
                fake.controller.reload_confirmed_wiring()
                self.assertEqual(fake.controller.recover_safe_field(), changed.safe_off_word)
            with self.assertRaisesRegex(RuntimeError, WIRING_CHANGED):
                adapter.require_relay_wiring(reload_if_idle=False)
            adapter.require_relay_wiring()
            self.assertEqual(self.ctrl.board.wiring, changed)

    def wait(self):
        deadline = time.monotonic() + 5
        while self.dialog._worker is not None and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertIsNone(self.dialog._worker)
        self.app.processEvents()

    def click(self, text):
        button = next(b for b in self.dialog.findChildren(QtWidgets.QPushButton)
                      if b.isVisible() and b.text() == text)
        self.assertTrue(button.isEnabled())
        button.click()
        self.wait()

    def open_dialog(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        dialog = self.dialog = RelayWiringSetup(self.ctrl, self.saved, 1)
        dialog.show()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(self.wait)
        self.addCleanup(lambda: dialog.reject() if dialog.isVisible() else None)
        self.assertFalse(dialog._arm.isChecked())
        self.assertFalse(dialog._raw_buttons[1, False].isEnabled())
        dialog._attest.click()
        dialog._arm.click()
        self.wait()
        self.assertTrue(dialog._manual.armed, dialog._error.text())
        return dialog

    def test_escape_after_edit_restores_saved_wiring(self):
        dialog = self.open_dialog()
        dialog._table.cellWidget(2, 2).setCurrentIndex(1)
        self.click("All released")
        self.assertEqual(self.fake.word, 14)
        dialog._raw_buttons[1, False].click()
        self.wait()
        self.assertIn("Commanded 12", dialog._readout.text())
        self.assertIn("Read back 12", dialog._readout.text())
        self.assertEqual(dialog._table.item(1, 4).text(), "Engaged")
        QTest.keyClick(dialog, QtCore.Qt.Key.Key_Escape)
        self.wait()
        self.assertTrue(dialog.outputs_verified_off)
        self.assertEqual(self.fake.word, 10)
        self.assertEqual(load_relay_wiring(), self.saved)

    def test_disarming_verifies_saved_release_and_blocks_another_raw_write(self):
        dialog = self.open_dialog()
        dialog._raw_buttons[0, True].click()
        self.wait()
        self.assertEqual(self.fake.word, 11)
        dialog._arm.click()
        self.wait()
        self.assertEqual(self.fake.word, 10)
        self.assertFalse(dialog._raw_buttons[0, True].isEnabled())
        with self.assertRaisesRegex(AdwinError, "Arm"):
            dialog._manual.raw(self.rows, 1, True)
        self.assertIsNone(self.session.store.pending())

    def test_raw_save_confirms_every_selection_and_verifies_new_cutoff(self):
        dialog = self.open_dialog()
        dialog._table.cellWidget(1, 2).setCurrentIndex(2)
        self.click("Save")
        self.assertIn("bits 1", dialog._error.text())
        dialog._table.cellWidget(1, 2).setCurrentIndex(0)
        for bit, role in ((1, "transverse"), (2, "axial")):
            combo = dialog._table.cellWidget(bit, 1)
            combo.setCurrentIndex(combo.findData(role))
        self.click("Save")
        self.assertEqual(self.fake.word, 8)
        dialog.findChild(QtWidgets.QLineEdit).setText("Operator")
        for action in ("Select Axial AF", "Select Transverse AF"):
            self.click(action)
            self.click("Yes")
        self.assertEqual(self.fake.word, 8)
        self.click("Yes, all disconnected")
        self.click("Test IRM bit 3")
        self.click("Yes")
        for bit in (4, 5):
            self.assertEqual(load_relay_wiring(), self.saved)
            self.click(f"Test unused bit {bit}")
            self.click("No")
        result = load_relay_wiring()
        self.assertTrue(dialog.outputs_verified_off)
        self.assertEqual(result.confirmed_by, "Operator")
        self.assertTrue(result.confirmed_utc)
        self.assertEqual(result.active_low, (3,))
        self.assertEqual(result.roles[1:3], ("transverse", "axial"))
        self.assertEqual(self.fake.word, 8)
        self.assertEqual(self.ctrl.last_safe_field_recovery["relay_readback"], 8)
        self.assertIsNone(self.session.store.pending())
