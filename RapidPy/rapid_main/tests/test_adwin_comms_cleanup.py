import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtTest import QTest

from adwin_comms import app as comms
from rapidpy_common.adwin_af import AdwinBoardConfig, AdwinError
from rapidpy_common.af_diagnostic_safety import station_profile
from tests.test_aux_adwin_safety import DiagnosticFixture
from rapidpy_common.relay_wiring import RelayWiring, save_relay_wiring


class AdwinCommsCleanupTests(DiagnosticFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.ctrl.board.wiring = RelayWiring().confirmed_in_tester()
        save_relay_wiring(self.ctrl.board.wiring)
        self.app = comms.QtWidgets.QApplication.instance() or comms.QtWidgets.QApplication([])
        original_font = self.app.font()
        self.addCleanup(lambda: self.app.setFont(original_font))
        font_path = Path("C:/Windows/Fonts/segoeui.ttf")
        if font_path.exists():
            font_id = comms.QtGui.QFontDatabase.addApplicationFont(str(font_path))
            self.addCleanup(lambda: comms.QtGui.QFontDatabase.removeApplicationFont(font_id))
        self.app.setFont(comms.QtGui.QFont("Segoe UI", 10))
        self.config_path = Path(self.directory.name) / "comms.json"
        config = patch.object(comms, "CONFIG_PATH", self.config_path)
        config.start()
        self.addCleanup(config.stop)
        factory = patch.object(comms, "AdwinAFController", return_value=self.ctrl)
        self.factory = factory.start()
        self.addCleanup(factory.stop)
        process = patch.object(comms, "_default_process_file", return_value=self.ctrl.board.process_file)
        process.start()
        self.addCleanup(process.stop)
        self.window = None

    def wait_for(self, condition):
        deadline = time.monotonic() + 3
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(5)
        self.assertTrue(condition(), "Tester worker failed to settle.")

    def make_window(self, *, startup=True):
        if startup:
            self.window = comms.AdwinCommsApp()
            self.wait_for(lambda: self.window._connect_worker is None)
        else:
            with patch.object(comms.AdwinCommsApp, "_try_init_dll", new=lambda self: None):
                self.window = comms.AdwinCommsApp()
            self.window._ctrl = self.ctrl
            self.window._booted = True
            self.window._update_hw_enabled()
        self.addCleanup(self.close_window)
        return self.window

    def close_window(self):
        self.ctrl.recover_safe_field.side_effect = None
        with patch.object(self.window, "_ask_close_action", return_value="close"):
            self.window.close()
            self.wait_for(lambda: not self.window._has_active_work() and self.window._close_worker is None)
            self.app.processEvents()

    def unfinished_diagnostic(self):
        return self.store.begin("af_diagnostic", {"action": "explicit_board_boot"}, station_profile(self.ctrl))

    def assert_ready(self, window):
        self.assertTrue(window._booted)
        self.assertIn("Board ready · Outputs verified off", window._lbl_boot_status.text())
        self.assertTrue(window._btn_board_retry.isHidden())

    def write_dac(self, window, volts=0.5, channel=1):
        window._spin_dac_direct.setValue(channel)
        window._spin_dac_v.setValue(volts)
        window._write_dac()
        self.wait_for(lambda: window._output_worker is None)

    def test_startup_recovers_booted_board_with_unfinished_diagnostic(self):
        self.unfinished_diagnostic()
        window = self.make_window()
        self.assert_ready(window)
        self.assertRegex(window._lbl_boot_status.text(), r"Recovered unfinished operation at \d\d:\d\d")
        self.assertIsNone(self.store.pending())
        self.ctrl.boot_board.assert_not_called()
        self.ctrl.recover_safe_field.assert_called_once()

    def test_startup_verifies_booted_board_without_pending_diagnostic(self):
        self.assert_ready(self.make_window())
        self.ctrl.boot_board.assert_not_called()
        self.ctrl.recover_safe_field.assert_called_once()

    def test_timeout_with_pending_boots_for_recovery(self):
        self.unfinished_diagnostic()
        self.ctrl.test_version.side_effect = [AdwinError("ADTest_Version failed. ADwin error 2: Timeout"), 0]
        window = self.make_window()
        self.assert_ready(window)
        self.assertIsNone(self.store.pending())
        self.ctrl.boot_board.assert_called_once()
        self.ctrl.recover_safe_field.assert_called_once()
        self.assertEqual(self.store.read()["record"]["operation"]["recovered_by"], "explicit_board_boot")

    def test_unbooted_without_pending_boots_inside_journaled_operation(self):
        self.ctrl.test_version.side_effect = [AdwinError("ADwin error 2: Timeout"), 0]
        self.ctrl.boot_board.side_effect = lambda: self.assertEqual(
            self.store.pending()["plan"]["action"], "explicit_board_boot",
        )
        window = self.make_window()
        self.assert_ready(window)
        self.ctrl.boot_board.assert_called_once()
        self.ctrl.recover_safe_field.assert_called_once()
        self.assertIsNone(self.store.pending())

    def test_failed_boot_is_attempted_once_until_operator_retries(self):
        token = self.unfinished_diagnostic()
        self.ctrl.test_version.side_effect = AdwinError("ADwin error 2: Timeout")
        self.ctrl.boot_board.side_effect = AdwinError("Cable disconnected during boot")
        window = self.make_window()
        self.ctrl.boot_board.assert_called_once()
        self.assertEqual(self.store.pending()["token"], token)
        self.assertEqual(window._lbl_boot_status.property("status"), "error")
        self.assertEqual(window._btn_board_retry.text(), "Recover now")
        self.assertFalse(window._btn_board_retry.isHidden())
        self.ctrl.boot_board.side_effect = None
        self.ctrl.test_version.side_effect = [AdwinError("The board is not booted"), 0]
        window._btn_board_retry.click()
        self.wait_for(lambda: window._connect_worker is None)
        self.assert_ready(window)
        self.assertEqual(self.ctrl.boot_board.call_count, 2)
        self.assertIsNone(self.store.pending())

    def test_unsupported_device_errors_show_retry_without_booting(self):
        for code in (11, 3000):
            with self.subTest(code=code):
                self.ctrl.test_version.side_effect = AdwinError(f"ADTest_Version failed. ADwin error {code}.")
                window = comms.AdwinCommsApp()
                self.wait_for(lambda: window._connect_worker is None)
                self.assertEqual(window._lbl_boot_status.property("status"), "error")
                self.assertIn("Check USB cable and power", window._lbl_boot_status.text())
                self.assertIn("ADconfig", window._lbl_boot_status.text())
                self.assertEqual(window._btn_board_retry.text(), "Retry")
                self.assertFalse(window._btn_board_retry.isHidden())
                window.close()
        self.ctrl.boot_board.assert_not_called()
        self.ctrl.recover_safe_field.assert_not_called()

    def test_missing_driver_shows_retry(self):
        self.factory.side_effect = AdwinError("ADwin DLL not found")
        window = self.make_window()
        self.assertIn("Install or repair the ADwin driver", window._lbl_boot_status.text())
        self.assertEqual(window._btn_board_retry.text(), "Retry")
        self.ctrl.boot_board.assert_not_called()

    def test_main_app_record_is_left_untouched(self):
        self.store.begin("pulse", {}, {})
        pending = self.store.pending()
        window = self.make_window()
        self.assertIn("RAPID main", window._lbl_boot_status.text())
        self.assertEqual(self.store.pending(), pending)
        self.factory.assert_not_called()

    def test_recover_outputs_button_runs_boot_recovery(self):
        self.unfinished_diagnostic()
        self.ctrl.test_version.side_effect = [AdwinError("ADwin error 2: Timeout"), 0]
        window = self.make_window(startup=False)
        window._btn_recover_outputs.click()
        self.wait_for(lambda: window._connect_worker is None)
        self.assert_ready(window)
        self.ctrl.boot_board.assert_called_once()
        self.assertIsNone(self.store.pending())

    def test_recover_outputs_on_booted_board_does_not_boot(self):
        window = self.make_window(startup=False)
        window._btn_recover_outputs.click()
        self.wait_for(lambda: window._connect_worker is None)
        self.assert_ready(window)
        self.ctrl.boot_board.assert_not_called()
        self.ctrl.recover_safe_field.assert_called_once()

    def test_retry_on_booted_board_does_not_boot(self):
        self.ctrl.test_version.side_effect = [AdwinError("ADwin error 11"), 0]
        window = self.make_window()
        self.assertEqual(window._btn_board_retry.text(), "Retry")
        window._btn_board_retry.click()
        self.wait_for(lambda: window._connect_worker is None)
        self.assert_ready(window)
        self.ctrl.boot_board.assert_not_called()
        self.ctrl.recover_safe_field.assert_called_once()

    def test_force_reboot_boots_a_responding_board(self):
        window = self.make_window(startup=False)
        window._chk_force_reboot.setChecked(True)
        window._btn_boot.click()
        self.wait_for(lambda: window._connect_worker is None)
        self.assert_ready(window)
        self.ctrl.boot_board.assert_called_once()

    def test_held_outputs_are_released_before_both_worker_operations(self):
        window = self.make_window(startup=False)
        start_thread = comms.QtCore.QThread.start
        ui_thread = threading.get_ident()
        for handler in (window._run_selftest, window._run_sig):
            with self.subTest(handler=handler.__name__):
                self.write_dac(window)
                self.assertTrue(window._outputs_owned())
                release_threads = []
                diagnostic_started = Mock()

                def start(thread):
                    if isinstance(thread, comms.AdwinOutputWorker):
                        start_thread(thread)
                    else:
                        self.assertIsNone(self.store.pending())
                        diagnostic_started()

                self.ctrl.recover_safe_field.side_effect = lambda: release_threads.append(threading.get_ident())
                with patch.object(comms, "_default_process_file", return_value="sineout.T91"), patch.object(
                    comms.QtCore.QThread, "start", new=start,
                ), patch.object(window, "_log") as log:
                    handler()
                    self.assertFalse(window._btn_write_dac.isEnabled())
                    self.wait_for(lambda: diagnostic_started.called)
                diagnostic_started.assert_called_once()
                self.assertEqual(len(release_threads), 1)
                self.assertNotEqual(release_threads[0], ui_thread)
                log.assert_any_call("Released held outputs (verified off)")
                self.assertFalse(window._outputs_owned())
                window._cleanup_selftest()
                window._cleanup_worker()
                self.ctrl.recover_safe_field.side_effect = None

    def test_manual_commands_share_ownership_until_all_outputs_are_off(self):
        window = self.make_window(startup=False)
        self.write_dac(window)
        self.write_dac(window, 0.75, channel=2)
        first_token = self.store.pending()["token"]
        self.ctrl.get_digout.side_effect = [1, 3, 0, 0]
        for bit, checked, word in ((0, True, 1), (1, True, 3), (0, False, 0), (1, False, 0)):
            window._relay_toggled(bit, checked)
            self.wait_for(lambda: window._output_worker is None)
            self.assertEqual(window._digout_state, word)
            self.assertEqual(self.store.pending()["token"], first_token)
            self.ctrl.set_digout.assert_called_with(word)
        self.write_dac(window, 0)
        self.assertEqual(self.store.pending()["token"], first_token)
        self.ctrl.set_dac.assert_called_with(1, 0)
        self.ctrl.recover_safe_field.assert_called_once()
        self.write_dac(window, 0, channel=2)
        self.assert_ready(window)
        self.assertIsNone(self.store.pending())
        self.assertEqual(self.ctrl.recover_safe_field.call_count, 2)

    def test_unconfirmed_direct_dac_uses_live_relay_readback_and_interlocks_relay_switch(self):
        from rapidpy_common.adwin_af import AdwinBoardConfig
        from tests.test_relay_wiring import FakeAdwin

        save_relay_wiring(RelayWiring())
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        window = self.make_window(startup=False)
        window._ctrl = fake.controller
        self.write_dac(window)
        self.assertEqual(fake.dll.Set_DAC.call_args.args, (1, fake.controller.voltage_to_count(.5), 1))
        self.assertEqual(window._manual_dac_voltages[1], .5)
        fake.word = 1
        fake.dll.Set_DAC.reset_mock()
        self.write_dac(window, .6)
        fake.dll.Set_DAC.assert_not_called()
        self.assertEqual(window._manual_dac_voltages[1], .5)

        fake.word = 0
        fake.dll.Set_Digout.reset_mock()
        window._relay_toggled(0, True)
        self.wait_for(lambda: window._output_worker is None)
        fake.dll.Set_Digout.assert_not_called()
        self.assertEqual(fake.word, 0)
        self.write_dac(window, 0)
        self.assertIsNone(self.store.pending())

    def test_wizard_close_anyway_leaves_tester_in_recovery(self):
        window = self.make_window(startup=False)
        dialog = Mock(outputs_verified_off=False)
        dialog.exec.return_value = False
        with patch.object(comms, "RelayWiringSetup", return_value=dialog):
            window._open_relay_wiring_setup()
        self.assertFalse(window._booted)
        self.assertIn("outputs NOT verified", window._lbl_boot_status.text())
        self.assertIs(window._close_controller, self.ctrl)

    def test_role_labels_follow_shared_wiring_instead_of_legacy_labels(self):
        self.config_path.write_text(json.dumps({"bit_labels": {"4": "My output"}}), encoding="utf-8")
        save_relay_wiring(RelayWiring.from_masks(3, 17).confirmed_in_tester())
        window = self.make_window(startup=False)
        self.assertIn("Bit 4 - Transverse AF", window._relay_btns[4].text())

    def test_startup_shows_logical_state_from_failed_and_retried_active_low_readback(self):
        from tests.test_relay_wiring import FakeAdwin
        save_relay_wiring(RelayWiring(active_low=(1, 2)).confirmed_in_tester())
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        fake.controller.test_version = Mock(return_value=1)
        fake.dll.Get_Digout.side_effect = lambda dev: 0
        self.factory.return_value = fake.controller
        window = self.make_window()
        self.assertFalse(window._booted)
        self.assertEqual([b.isChecked() for b in window._relay_btns[:3]], [False, True, True])
        fake.dll.Get_Digout.side_effect = lambda dev: fake.word
        window._all_relays_off()
        self.wait_for(lambda: window._connect_worker is None)
        self.assert_ready(window)
        self.assertIn("0x06", window._lbl_digout.text())
        self.assertFalse(any(b.isChecked() for b in window._relay_btns))
        fake.word = 5
        window._start_connect_worker()
        self.wait_for(lambda: window._connect_worker is None)
        self.assertEqual([b.isChecked() for b in window._relay_btns[:3]], [True, True, False])

    def test_active_low_common_resets_both_coils_and_zero_readback_blocks_close(self):
        from tests.test_relay_wiring import FakeAdwin
        wiring = RelayWiring(("af_common", "transverse", "axial", "unused", "unused", "unused"),
                             active_low=(1, 2)).confirmed_in_tester()
        save_relay_wiring(wiring)
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        window = self.make_window(startup=False)
        window._ctrl = fake.controller
        window._read_digout()
        self.assertEqual([b.isChecked() for b in window._relay_btns[:3]], [False, True, True])
        for bit, checked, physical in [(0, True, 7), (1, True, 5), (0, False, 6),
                                       (2, True, 2), (0, True, 7), (0, False, 6)]:
            before = fake.dll.Set_Digout.call_count
            window._relay_toggled(bit, checked)
            self.wait_for(lambda: window._output_worker is None)
            self.assertEqual(fake.word, physical)
            self.assertEqual(fake.dll.Set_Digout.call_count - before, 2 if before == 0 or bit == 2 else 1)
            if bit == 0:
                self.assertFalse(any(b.isChecked() for b in window._relay_btns[1:3]))
        self.assertFalse(window._outputs_owned())
        fake.dll.Get_Digout.side_effect = lambda dev: 0
        with patch.object(window, "_ask_close_action", return_value=None) as ask:
            window.close()
            self.wait_for(lambda: ask.called)
        self.assertFalse(window._close_verified)
        fake.dll.Get_Digout.side_effect = lambda dev: fake.word
        window.close()
        self.wait_for(lambda: window._close_verified)
        self.assertEqual(fake.word, 6)

    def test_tester_toggle_refuses_other_coil_while_axial_is_selected(self):
        from rapidpy_common.adwin_af import AdwinBoardConfig
        from tests.test_relay_wiring import FakeAdwin

        save_relay_wiring(RelayWiring().confirmed_in_tester())
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        window = self.make_window(startup=False)
        window._ctrl = fake.controller
        window._relay_toggled(1, True)
        self.wait_for(lambda: window._output_worker is None)
        self.assertEqual(fake.word, 2)
        writes = fake.dll.Set_Digout.call_count
        with patch.object(window, "_log") as log:
            window._relay_toggled(2, True)
            self.wait_for(lambda: window._output_worker is None)
            self.assertTrue(any("both be connected" in str(entry) for entry in log.call_args_list))
        self.assertEqual(fake.dll.Set_Digout.call_count, writes)
        self.assertEqual(fake.word, 2)
        window._select_af_relay("off")
        self.wait_for(lambda: window._output_worker is None)
        self.assertEqual(fake.word, 0)

    def test_relay_presets_use_safe_switch_over_off_ui_thread(self):
        save_relay_wiring(RelayWiring.from_masks(3, 17).confirmed_in_tester())
        window = self.make_window(startup=False)
        traffic = []
        ui_thread = threading.get_ident()

        def select(coil):
            traffic.append((coil, threading.get_ident()))
            return {"axial": 3, "transverse": 17}[coil]

        self.ctrl.set_af_relays.side_effect = select
        for coil, expected in (("axial", 3), ("transverse", 17), ("off", 0)):
            window._wiring_presets[coil].click()
            self.wait_for(lambda: window._output_worker is None)
            self.assertEqual(window._digout_state, expected)
        self.assertEqual([coil for coil, _ in traffic], ["axial", "transverse"])
        self.assertTrue(all(thread != ui_thread for _, thread in traffic))
        self.assertFalse(window._outputs_owned())

    def test_relay_preset_readback_mismatch_enters_recovery(self):
        save_relay_wiring(RelayWiring().confirmed_in_tester())
        window = self.make_window(startup=False)
        self.ctrl.set_af_relays.side_effect = AdwinError("Selected AF coil relay readback did not match.")
        window._wiring_presets["axial"].click()
        self.wait_for(lambda: window._output_worker is None)
        self.ctrl.set_af_relays.assert_called_once_with("axial")
        self.assertFalse(window._booted)

    def test_zero_with_no_held_outputs_verifies_without_opening_manual_record(self):
        window = self.make_window(startup=False)
        self.write_dac(window, 0)
        self.assert_ready(window)
        self.assertFalse(window._outputs_owned())
        self.assertIsNone(self.store.read())
        self.ctrl.recover_safe_field.assert_called_once()

    def test_manual_dac_write_runs_off_ui_thread_with_controls_disabled(self):
        window = self.make_window(startup=False)
        entered, proceed = threading.Event(), threading.Event()
        write_threads = []

        def write(*_):
            write_threads.append(threading.get_ident())
            entered.set()
            proceed.wait(3)

        self.ctrl.set_dac.side_effect = write
        window._spin_dac_v.setValue(0.5)
        window._write_dac()
        try:
            self.wait_for(entered.is_set)
            self.assertFalse(window._btn_write_dac.isEnabled())
            self.assertFalse(window._relay_btns[0].isEnabled())
            self.assertIn("Writing manual output", window._lbl_boot_status.text())
            self.assertNotEqual(write_threads, [threading.get_ident()])
        finally:
            proceed.set()
            self.wait_for(lambda: window._output_worker is None)
        self.assertTrue(window._btn_write_dac.isEnabled())

    def test_close_verifies_booted_board_without_manual_owner(self):
        window = self.make_window(startup=False)
        with (patch.object(window, "_sync_cfg", wraps=window._sync_cfg) as save,
              patch.object(comms, "_write_layout_settings", wraps=comms._write_layout_settings) as layout):
            self.assertFalse(window.close())
            save.assert_not_called()
            layout.assert_called_once_with(window._cfg)
            self.wait_for(lambda: save.called)
        self.ctrl.recover_safe_field.assert_called_once()
        self.ctrl.boot_board.assert_not_called()
        self.assertTrue(window._close_verified)

    def test_close_after_timeout_still_verifies_if_command_settles(self):
        window = self.make_window(startup=False)
        window._worker_thread = Mock()
        with patch.object(window, "_ask_close_action", return_value="close"):
            self.assertFalse(window.close())
            window._on_close_timeout()
            window._worker_thread = None
            window._continue_close()
            self.wait_for(lambda: window._close_verified)
        self.ctrl.recover_safe_field.assert_called_once_with()
        self.ctrl.boot_board.assert_not_called()

    def test_layout_failure_and_lost_connection_do_not_skip_previous_boards(self):
        window = self.make_window(startup=False)
        other = Mock(board=AdwinBoardConfig(board_num=2), limits=self.ctrl.limits)
        window._session_controllers = {1: self.ctrl, 2: other}
        window._close_controller = other
        window._booted, window._ctrl = False, None
        with patch.object(window, "_save_layout", side_effect=OSError("disk full")):
            window.close()
            self.wait_for(lambda: window._close_verified)
        for ctrl in (self.ctrl, other):
            ctrl.recover_safe_field.assert_called_once_with()
            ctrl.boot_board.assert_not_called()

    def test_close_retries_failed_manual_cleanup_then_verifies(self):
        window = self.make_window(startup=False)
        self.write_dac(window)
        self.ctrl.recover_safe_field.side_effect = [RuntimeError("Relay readback high"), None]
        with patch.object(window, "_ask_close_action", return_value="retry") as dialog:
            self.assertFalse(window.close())
            self.wait_for(lambda: window._close_verified)
        dialog.assert_called_once_with("AF diagnostic output recovery failed: Relay readback high")
        self.assertIsNone(self.store.pending())
        self.assertFalse(window._outputs_owned())

    def test_close_anyway_after_failed_verification_preserves_pending(self):
        window = self.make_window(startup=False)
        self.write_dac(window)
        token = self.store.pending()["token"]
        self.ctrl.recover_safe_field.side_effect = RuntimeError("Relay readback high")
        with patch.object(window, "_ask_close_action", return_value="close") as dialog, patch.object(
            comms.QtWidgets.QApplication, "quit",
        ) as quit_app, patch.object(comms, "append_tester_log", wraps=comms.append_tester_log) as log:
            self.assertFalse(window.close())
            self.wait_for(lambda: quit_app.called)
        self.assertTrue(any("Outputs were not verified off" in call.args[0] for call in log.call_args_list))
        dialog.assert_called_once_with("AF diagnostic output recovery failed: Relay readback high")
        self.assertFalse(window._close_verified)
        self.assertEqual(self.store.pending()["token"], token)

    def test_close_timeout_offers_choice_without_waiting_on_a_worker(self):
        window = self.make_window(startup=False)
        window._worker_thread = Mock()
        window._worker_thread.isRunning.return_value = True
        with patch.object(window, "_ask_close_action", return_value="retry") as dialog:
            self.assertFalse(window.close())
            self.assertEqual(window._close_timer.interval(), 5000)
            try:
                window._on_close_timeout()
                dialog.assert_called_once()
                self.assertTrue(window._close_timer.isActive())
                window._worker_thread.wait.assert_not_called()
                self.ctrl.recover_safe_field.assert_not_called()
            finally:
                window._worker_thread = None

    def test_close_anyway_keeps_window_open_until_bounded_exit(self):
        window = self.make_window(startup=False)
        window.show()
        thread = Mock()
        thread.isRunning.return_value = True
        window._worker_thread = thread
        try:
            with patch.object(window, "_ask_close_action", return_value="close"), patch.object(
                comms.os, "_exit",
            ) as hard_exit, patch.object(comms.QtWidgets.QApplication, "quit") as quit_app:
                self.assertFalse(window.close())
                self.assertTrue(window.isVisible())
                self.assertIn("Waiting for the board call to finish", window._lbl_boot_status.text())
                window._on_close_timeout()
                self.assertTrue(window.isVisible())
                hard_exit.assert_not_called()
                self.assertEqual(window._close_timer.interval(), 500)
                window._on_close_timeout()
                hard_exit.assert_called_once_with(1)
                quit_app.assert_not_called()
            thread.terminate.assert_not_called()
        finally:
            window._worker_thread = None
            window._close_timer.stop()


class TesterResultsFolderTests(unittest.TestCase):
    def test_log_lines_go_to_a_dated_file_in_the_fixed_folder(self):
        import tempfile
        from datetime import datetime
        from unittest import mock
        from adwin_comms import app as comms_app
        with tempfile.TemporaryDirectory() as station, mock.patch.dict(os.environ, {"RAPID_STATION_DATA_DIR": station}):
            path = comms_app.append_tester_log("[12:00:00] hello", when=datetime(2026, 12, 11, 12, 0, 0))
            comms_app.append_tester_log("[12:00:01] again", when=datetime(2026, 12, 11, 12, 0, 1))
            self.assertEqual(path, Path(station) / "adwin_tester" / "logs" / "adwin_tester_2026-12-11.log")
            self.assertEqual(path.read_text(encoding="utf-8").splitlines(),
                             ["2026-12-11 [12:00:00] hello", "2026-12-11 [12:00:01] again"])
            self.assertEqual(comms_app.tester_results_directory("exports"), Path(station) / "adwin_tester" / "exports")
