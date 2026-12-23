import json
import os
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from adwin_comms import app as comms
from rapidpy_common.adwin_af import AdwinBoardConfig, AdwinError
from rapidpy_common.af_diagnostic_safety import ManualAdwinDiagnostic, station_profile
from rapidpy_common.safety_ui import lock_app_instance
from tests.af_fakes import other_process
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
            self.app.processEvents()
            time.sleep(.005)  # Yield the GIL to the Python worker between Qt events.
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
        # Simulate a previous process, with this PID now reused by the test runner.
        with patch("rapidpy_common.hardware_safety.process_creation_time", return_value="previous"):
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

    def test_live_held_record_blocks_second_window_before_driver_even_on_retry(self):
        manual = ManualAdwinDiagnostic(self.ctrl)
        manual.write({"coil": "axial"}, lambda: 3)
        owner = self.store.pending()["owner"]
        try:
            with patch("rapidpy_common.hardware_safety.os.getpid", return_value=owner["pid"] + 1):
                original = self.path.read_bytes()
                self.ctrl.reset_mock()
                window = self.make_window()
                self.assertIn("ADwin outputs are held by ADwin Communication Tester "
                              f"(PID {owner['pid']}). Close it there or use it there.",
                              window._lbl_boot_status.text())
                for button in (window._btn_boot, window._btn_run_sig, window._btn_recover_outputs,
                               window._btn_diag_scan):
                    self.assertFalse(button.isEnabled())
                window._btn_board_retry.click()
                self.wait_for(lambda: window._connect_worker is None)
                window.close()
                self.factory.assert_not_called()
                self.assertEqual(self.ctrl.mock_calls, [])
                self.assertTrue(manual.active)
                self.assertEqual(self.path.read_bytes(), original)
        finally:
            manual.close()

    def test_live_owner_appearing_during_probe_blocks_cutoff(self):
        with other_process("af_tuner") as (owner, lookup):
            def claim_during_probe():
                self.store.begin("af_diagnostic", {"action": "dense_capture"}, station_profile(self.ctrl))
                return 0

            self.ctrl.test_version.side_effect = claim_during_probe
            window = self.make_window()
            self.assertIn(f"held by AF Tuner (PID {owner['pid']})", window._lbl_boot_status.text())
            self.assertFalse(window._btn_boot.isEnabled())
            self.assertFalse(window._btn_recover_outputs.isEnabled())
            self.ctrl.recover_safe_field.assert_not_called()
            self.ctrl.boot_board.assert_not_called()
            self.assertEqual(self.store.pending()["owner"], owner)

            lookup.return_value = None
            self.ctrl.test_version.side_effect = None
            window._btn_board_retry.click()
            self.wait_for(lambda: window._connect_worker is None)
            self.assert_ready(window)
            self.ctrl.recover_safe_field.assert_called_once_with()
            self.assertIsNone(self.store.pending())

    def test_dead_manual_owner_recovers_without_boot(self):
        with other_process("adwin_comms") as (_, lookup):
            token = self.store.begin("af_diagnostic", {"action": "manual_output"}, station_profile(self.ctrl))
            lookup.return_value = None
            self.assert_ready(self.make_window())
            self.ctrl.recover_safe_field.assert_called_once_with()
            self.ctrl.boot_board.assert_not_called()
            self.assertIsNone(self.store.pending())
            self.assertEqual(self.store.read()["token"], token)

    def test_duplicate_launch_exits_before_window_or_history_writer(self):
        from af_clip_test import app as clip
        from af_tuner import app as tuner
        from xyz_control import app as xyz

        with (patch.object(comms.QtWidgets.QMessageBox, "information") as notice,
              patch("rapidpy_common.af_history.start_history_writer") as start_history):
            for module, app_id, window in ((comms, "adwin_comms", "AdwinCommsApp"),
                                           (tuner, "af_tuner", "MainWindow"),
                                           (clip, "af_clip_test", "MainWindow"),
                                           (xyz, "xyz_control", "MainWindow")):
                lock = lock_app_instance(app_id)
                self.assertTrue(lock.isLocked())
                self.addCleanup(lock.unlock)
                with patch.object(module, window, side_effect=AssertionError("Duplicate window")):
                    self.assertEqual(module.main(), 1)
                self.assertIn("already open", notice.call_args.args[2])
            self.assertEqual(notice.call_count, 4)
            start_history.assert_not_called()
            self.factory.assert_not_called()

    def test_lock_reclaims_a_crashed_instance_and_releases_cleanly(self):
        path = Path(self.directory.name) / "station" / "locks" / "adwin_comms.lock"
        first = lock_app_instance("adwin_comms")
        contents = path.read_bytes().split(b"\n", 1)[1]
        first.unlock()
        self.assertFalse(path.exists())
        # Preserve Qt's host metadata, substituting an impossible Windows/Linux PID.
        path.write_bytes(b"2147483647\n" + contents)
        with patch.object(comms.QtWidgets.QMessageBox, "information") as notice:
            replacement = lock_app_instance("adwin_comms")
            notice.assert_not_called()
            self.assertTrue(replacement.isLocked())
            replacement.unlock()
        self.assertFalse(path.exists())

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
        with patch("rapidpy_common.hardware_safety.process_creation_time", return_value="previous"):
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
        window._combo_test.setCurrentIndex(window._combo_test.findData("sine"))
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

    def sine_fixture(self, wiring=None):
        from tests.test_relay_wiring import FakeAdwin

        wiring = wiring or RelayWiring(active_low=(0, 1)).confirmed_in_tester()
        save_relay_wiring(wiring)
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        fake.word = wiring.safe_off_word
        ctrl = fake.controller
        ctrl.boot_board = Mock()
        ctrl.load_process = Mock()
        ctrl.set_par, ctrl.set_fpar = Mock(), Mock()
        ctrl.get_fpar = Mock(side_effect={6: .001, 7: 200.}.__getitem__)
        ctrl.get_data_long = Mock(return_value=[32768, 33000])
        fake.process_status.update({4: 7, 5: 12, 6: 12, 7: 0, 8: 1})
        fake.dll.ADB_Stop.return_value = 0
        ctrl.run_dense_loopback = Mock(wraps=ctrl.run_dense_loopback)
        self.station = Path(self.directory.name) / "rapid.json"
        self.station.write_text(json.dumps(dict(af_demag=dict(axial_frequency_hz=877., transverse_frequency_hz=316.))))
        self.enterContext(patch.dict(os.environ, RAPID_AF_HISTORY_DISABLED="1", RAPID_CONFIG=str(self.station)))
        self.enterContext(patch("rapidpy_common.adwin_af.time", Mock(monotonic=time.monotonic)))
        window = self.make_window(startup=False)
        window._ctrl = ctrl
        window._combo_test.setCurrentIndex(window._combo_test.findData("sine"))
        window._spin_amp.setValue(.5)
        return window, fake, wiring

    def ramp_fixture(self, *, gain=.4, reached=None):
        """A booted board whose ramp ends with the given monitor/drive gain."""
        window, fake, wiring = self.sine_fixture()
        table = [[.1, 6.], [1., 60.], [4., 240.]]
        self.station.write_text(json.dumps(dict(af_demag=dict(
            enabled=True, system="ADWIN", board=1, monitor_adc_chan=1, ramp_dac_chan=1, calibration_source="VB6",
            axial_frequency_hz=877., transverse_frequency_hz=316., axial_calibrated=True, transverse_calibrated=True,
            axial_calibration=table, transverse_calibration=table, axial_max_mT=240., transverse_max_mT=150.,
            axial_min_mT=1., transverse_min_mT=1., axial_ramp_max_v=9.3, axial_monitor_max_v=10., axial_ramp_up_vps=5.,
            transverse_ramp_max_v=10., transverse_monitor_max_v=4., transverse_ramp_up_vps=5., io_rate_hz=50000.,
            ramp_up_min_ms=500., ramp_up_max_ms=1000., ramp_down_min_periods=750, ramp_down_max_periods=5000,
            ramp_down_periods_per_v=200., hold_peak_periods=100))))
        ctrl = fake.controller
        drive = .25
        monitor = drive * gain if reached is None else reached
        counts = {31: [32768 + round(monitor * 3276.8 * k) for k in (0, 1, -1, 1, 0)],
                  32: [32768 + round(drive * 3276.8 * k) for k in (0, 1, -1, 1, 0)]}
        ctrl.get_data_long = Mock(side_effect=lambda number, first, count: counts[number][:count])
        ctrl.get_fpar = Mock(side_effect={4: monitor, 5: drive, 6: 2e-5, 7: 57., 32: .3}.__getitem__)
        fake.process_status.update({4: 7, 5: 7, 6: 7, 7: 2, 8: 4})
        ctrl.run_ramp = Mock(wraps=ctrl.run_ramp)
        self.ratio = self.enterContext(patch.object(comms, "recent_ratio", return_value=.4))
        self.enterContext(patch.dict(os.environ, RAPID_AF_HISTORY_DIR=str(Path(self.directory.name) / "history")))
        window._combo_test.setCurrentIndex(window._combo_test.findData("calibrated"))
        window._combo_sig_coil.setCurrentIndex(window._combo_sig_coil.findData("axial"))
        return window, fake, wiring

    def test_calibrated_ramp_uses_the_vb6_table_and_stays_under_the_drive_limit(self):
        window, fake, wiring = self.ramp_fixture()
        window._spin_ramp_field.setValue(6.)
        self.assertIn("ADC reads 0.100 V (6 mT)", window._lbl_ramp_plan.text())
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        request = fake.controller.run_ramp.call_args.args[0]
        self.assertEqual((request.active_coil, request.sine_freq_hz, request.ramp_mode), ("axial", 877., 2))
        self.assertAlmostEqual(request.peak_monitor_voltage, .1)
        self.assertAlmostEqual(request.ramp_peak_voltage, .093)
        limits = {call.args[0]: call.args[1] for call in fake.controller.set_fpar.call_args_list}
        self.assertAlmostEqual(limits[36], .1 / .4 * 1.5)  # half over what this coil should need, not 9.3 V
        self.assertIn("Reached the target", window._lbl_sig_status.text())
        self.assertIn("0.250 V drive", window._lbl_sig_status.text())
        self.wait_for(lambda: bool(window._dense_plot.series))
        self.assertEqual(len(window._capture.adc_v), 5)
        self.assertEqual(fake.word, wiring.axial_word)  # held at 0 V like the sine test
        self.assertTrue(window._outputs_owned())

    def test_uncalibrated_ramp_takes_the_adc_voltage_and_reports_a_short_ramp(self):
        window, fake, wiring = self.ramp_fixture(reached=.12)
        window._combo_test.setCurrentIndex(window._combo_test.findData("uncalibrated"))
        self.assertFalse(window._spin_ramp_monitor.isHidden())
        self.assertTrue(window._spin_ramp_field.isHidden())
        window._combo_sig_coil.setCurrentIndex(window._combo_sig_coil.findData("transverse"))
        window._spin_ramp_monitor.setValue(.2)
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        request = fake.controller.run_ramp.call_args.args[0]
        self.assertEqual((request.active_coil, request.sine_freq_hz), ("transverse", 316.))
        self.assertAlmostEqual(request.peak_monitor_voltage, .2)
        self.assertAlmostEqual(request.ramp_peak_voltage, .25)  # VB6 halves the transverse drive
        self.assertIn("Ended below the target", window._lbl_sig_status.text())

    def test_ramp_is_refused_without_a_coil_or_above_the_drive_limit(self):
        window, fake, wiring = self.ramp_fixture()
        window._spin_ramp_field.setValue(200.)
        window._run_sig()
        self.assertIn("above the 1 V limit", window._lbl_sig_status.text())
        window._spin_ramp_field.setValue(42.)  # starts at 0.65 V but should need 1.75 V
        window._run_sig()
        self.assertIn("should need about 1.75 V", window._lbl_sig_status.text())
        self.ratio.return_value = None  # no good run saved: VB6's starting drive sets the cap
        window._coil_ratios.clear()
        window._spin_ramp_field.setValue(6.)
        self.assertIn("stops at 0.14 V. Run Constant sine first", window._lbl_ramp_plan.text())
        window._spin_ramp_field.setValue(5.)
        window._combo_sig_coil.setCurrentIndex(0)
        window._run_sig()
        self.assertIn("needs a coil", window._lbl_sig_status.text())
        fake.controller.run_ramp.assert_not_called()

    def test_stopped_ramp_ends_with_both_dacs_at_zero(self):
        window, fake, wiring = self.ramp_fixture()
        fake.process_status[4] = 3  # still ramping
        window._run_sig()
        self.wait_for(lambda: bool(fake.controller.set_fpar.call_args_list))
        window._stop_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.assertEqual(window._lbl_sig_status.text(), "Stopped.", window._console.toPlainText())
        fake.dll.ADB_Stop.assert_called()
        self.assertTrue(fake.controller.last_safe_field_recovery["outputs_zero_confirmed"])

    def test_quit_after_axial_loopback_writes_and_verifies_original_hold_off(self):
        station = RelayWiring(("af_common", "transverse", "axial", "irm", "unused", "unused"),
                              active_low=(1, 2)).confirmed_in_tester()
        window, fake, wiring = self.sine_fixture(station)
        window.show()
        window._combo_sig_coil.setCurrentIndex(window._combo_sig_coil.findData("axial"))
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.assertEqual(window._lbl_sig_status.text(), "Done.", window._console.toPlainText())
        self.assertEqual(fake.word, 0x03)
        held = self.store.pending()
        self.assertEqual(held["owner"]["app_id"], "adwin_comms")
        self.assertEqual(held["plan"]["action"], "manual_output")
        self.assertTrue(window._outputs_owned())
        fake.dll.reset_mock()
        window.close()
        self.wait_for(lambda: window._close_verified and window.isHidden())
        self.assertEqual(fake.word, wiring.safe_off_word)
        self.assertEqual(fake.dll.Set_Digout.call_args.args[0], 0x06)
        fake.dll.Get_Digout.assert_called()
        self.assertEqual(fake.controller.last_safe_field_recovery["relay_readback"], 0x06)
        self.assertTrue(fake.controller.last_safe_field_recovery["safe_state_confirmed"])
        self.assertIsNone(self.store.pending())
        settled = self.store.read()
        self.assertEqual(settled["token"], held["token"])
        self.assertEqual(settled["record"]["schema"], "rapidpy.af.diagnostic.v1")
        self.assertEqual(settled["record"]["observations"][-1]["value"], 0x06)

    def test_loopback_coil_follows_complete_logical_readback_only(self):
        window, fake, wiring = self.sine_fixture()
        combo = window._combo_sig_coil
        self.assertEqual([combo.itemText(i) for i in range(combo.count())],
                         ["None (relays released)", "Axial AF", "Transverse AF"])
        self.assertEqual(combo.currentData(), "off")
        for logical, coil in [(3, "axial"), (5, "transverse"), (1, "off"), (7, "off"), (0, "off")]:
            fake.word = wiring.physical_word(logical)
            window._read_digout()
            self.assertEqual(combo.currentData(), coil)
            expected = wiring.safe_off_word if coil == "off" else fake.word
            self.assertIn(f"0x{expected:02X}", window._lbl_sig_word.text())

    def test_selected_coil_sets_and_locks_the_loopback_frequency(self):
        window, fake, wiring = self.sine_fixture()
        window._spin_freq.setValue(7)
        window._spin_iorate.setValue(1000)
        for index, frequency in ((1, 877), (2, 316), (1, 877)):
            window._combo_sig_coil.setCurrentIndex(index)
            self.assertEqual(window._spin_freq.value(), frequency)
            self.assertFalse(window._spin_freq.isEnabled())
            self.assertGreaterEqual(window._spin_iorate.value(), 20 * frequency)
            window._sync_cfg()
            self.assertEqual(window._cfg.sig_freq, 7)
        window._spin_freq.setValue(316)  # whatever the field says, the coil decides
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.assertEqual(window._lbl_sig_status.text(), "Done.", window._console.toPlainText())
        request = fake.controller.run_dense_loopback.call_args.args[0]
        self.assertEqual((request.active_coil, request.sine_freq_hz), ("axial", 877))
        window._combo_sig_coil.setCurrentIndex(0)
        self.assertEqual(window._spin_freq.value(), 7)
        self.assertTrue(window._spin_freq.isEnabled())

    def test_loopback_refuses_a_coil_with_a_wrong_or_missing_frequency(self):
        window, fake, wiring = self.sine_fixture()
        worker = comms.SineLoopbackWorker(fake.controller, 316, .5, 1, 20000, 1, 1, active_coil="axial")
        failures = []
        worker.failed.connect(failures.append)
        worker.run()
        self.assertIn("axial coil runs only at 877 Hz", failures[0])
        for text in ("{}", '{"af_demag": {"axial_frequency_hz": 0}}', "broken"):
            self.station.write_text(text)
            window._combo_sig_coil.setCurrentIndex(0)
            window._combo_sig_coil.setCurrentIndex(1)
            window._run_sig()
            self.assertFalse(window._has_active_work())
            self.assertIn("No axial coil frequency is saved", window._lbl_sig_status.text())
        fake.controller.run_dense_loopback.assert_not_called()
        self.assertEqual(fake.word, wiring.safe_off_word)

    def test_run_history_lists_saved_runs_and_draws_the_selected_one(self):
        from rapidpy_common.af_history import AfHistory
        window, fake, wiring = self.sine_fixture()
        history = AfHistory(Path(self.directory.name) / "history")
        for minute, coil, frequency, scale in ((1, "axial", 877., .4), (2, "transverse", 316., .5)):
            drive = [round(300 * (-1) ** i) for i in range(400)]
            history.append(dict(source="adwin_comms", operation="sine_loopback", coil=coil, outcome="ok",
                                utc=f"2026-12-22T22:{minute:02d}:00+00:00", timestep_s=.001, points_per_period=2.,
                                ramp=dict(sine_freq_hz=frequency, duration_s=.4, active_coil=coil),
                                ramp_up_last_point=2, ramp_down_first_point=398),
                           [32768 + round(v * scale) for v in drive], [32768 + v for v in drive])
        panel = window._run_history
        panel._history = history
        panel.refresh()
        self.wait_for(lambda: panel.table.rowCount() == 2)
        self.assertEqual([panel.table.item(0, c).text() for c in (2, 3, 6)], ["Transverse", "316 Hz", "0.500"])
        fake.dll.reset_mock()
        panel.table.selectRow(1)
        self.wait_for(lambda: bool(window._dense_plot.series))
        self.assertIn("Saved run", window._lbl_shown_run.text())
        self.assertIn("877 Hz", window._lbl_shown_run.text())
        self.assertAlmostEqual(max(window._capture.adc_v) / max(window._capture.dac_v), .4, places=2)
        self.assertEqual(fake.dll.mock_calls, [])  # looking never touches the board
        # A run that starts while a saved one is still opening keeps the plot.
        panel.table.selectRow(0)
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.wait_for(lambda: bool(window._dense_plot.series))
        self.assertEqual(window._lbl_shown_run.text(), "Latest run")

    def test_dac_and_adc_curves_can_be_switched_off_separately(self):
        window, *_ = self.sine_fixture()
        plot = window._dense_plot
        window._capture = Mock(points_per_period=2., timestep_s=.01)
        times = [i / 100 for i in range(200)]
        plot.load_capture(times, ((window._curve_dac, [(-1) ** i * 5. for i in range(200)]),
                                  (window._curve_adc, [(-1) ** i * .1 for i in range(200)])))
        self.wait_for(lambda: bool(plot.series))
        plot.fit()
        both = plot.view.viewRange()[1]
        dac, adc = window._curve_switches
        dac.setChecked(False)
        self.assertFalse(window._curve_dac.isVisible())
        self.assertTrue(window._curve_adc.isVisible())
        self.assertLess(plot.view.viewRange()[1][1], .2)
        dac.setChecked(True)
        self.assertEqual(plot.view.viewRange()[1], both)
        adc.setChecked(False)
        self.assertFalse(window._curve_adc.isVisible())
        dac.setChecked(False)
        plot.redraw()

    def test_loopback_keeps_verified_coil_and_lease_across_ui_handoff_until_close(self):
        window, fake, wiring = self.sine_fixture()
        window._select_af_relay("axial")
        self.wait_for(lambda: not window._has_active_work())
        self.assertEqual(window._combo_sig_coil.currentData(), "axial")
        for run in range(2):
            window._run_sig()
            self.assertFalse(window._combo_sig_coil.isEnabled())
            self.wait_for(lambda: not window._has_active_work())
            self.assertEqual(window._lbl_sig_status.text(), "Done.", window._console.toPlainText())
            self.assertTrue(window._combo_sig_coil.isEnabled())
            self.assertEqual(fake.controller.run_dense_loopback.call_count, run + 1)
            request = fake.controller.run_dense_loopback.call_args.args[0]
            self.assertEqual(request.active_coil, "axial")
            self.assertIsNone(request.diagnostic_ceiling_v)
            self.assertEqual(fake.word, wiring.axial_word)
            self.assertEqual(window._digout_state, wiring.axial_word)
            self.assertEqual([b.isChecked() for b in window._relay_btns[:3]], [True, True, False])
            self.assertEqual(fake.controller._dac_values, {1: 0., 2: 0.})
            self.assertTrue(fake.controller.last_safe_field_recovery["outputs_zero_confirmed"])
            self.assertTrue(window._outputs_owned())
            self.assertEqual(self.store.pending()["plan"]["initial_request"]["request"]["active_coil"], "axial")
            with self.assertRaises(comms.HardwareSafetyError), self.store.operation_lease():
                self.fail("Coil held without a lease")
        self.assertEqual(window._console.toPlainText().count(
            "coil=axial written=0x00 readback=0x00 mode=amplifier_connected amplitude=0.5 V"), 2)
        window.close()
        self.wait_for(lambda: window._close_verified)
        self.assertEqual(fake.word, wiring.safe_off_word)
        self.assertIsNone(self.store.pending())

    def test_loopback_clean_stop_holds_but_failed_stop_releases(self):
        window, fake, wiring = self.sine_fixture()
        entered, resume = threading.Event(), threading.Event()

        def start(*args):
            entered.set()
            resume.wait(3)
            return 0

        fake.dll.ADB_Start.side_effect = start
        for code in (0, 9):
            fake.dll.ADB_Stop.return_value = code
            entered.clear()
            resume.clear()
            window._combo_sig_coil.setCurrentIndex(2)
            window._run_sig()
            try:
                self.wait_for(entered.is_set)
                self.assertFalse(window._combo_sig_coil.isEnabled())
                window._stop_sig()
            finally:
                resume.set()
            self.wait_for(lambda: not window._has_active_work())
            self.assertEqual(window._lbl_sig_status.text().split()[0], "Stopped." if code == 0 else "Error.")
            self.assertEqual(window._outputs_owned(), code == 0)
            self.assertEqual(fake.word, wiring.transverse_word if code == 0 else wiring.safe_off_word)
            self.assertEqual(window._digout_state, fake.word)
            self.assertEqual(fake.controller._dac_values, {1: 0., 2: 0.})
        self.assertIsNone(self.store.pending())

    def test_loopback_post_capture_mismatch_or_zero_failure_runs_full_cutoff(self):
        window, fake, wiring = self.sine_fixture()
        recover = fake.controller.recover_safe_field
        for fault in ("readback", "zero"):
            def cleanup(*, clear_relays=True):
                result = recover(clear_relays=clear_relays)
                if not clear_relays:
                    if fault == "readback":
                        fake.word = wiring.transverse_word
                    else:
                        fake.controller.last_safe_field_recovery["outputs_zero_confirmed"] = False
                return result

            fake.controller.recover_safe_field = Mock(side_effect=cleanup)
            window._combo_sig_coil.setCurrentIndex(1)
            window._run_sig()
            self.wait_for(lambda: not window._has_active_work())
            self.assertTrue(window._lbl_sig_status.text().startswith("Error."))
            self.assertFalse(window._outputs_owned())
            self.assertTrue(fake.controller.last_safe_field_recovery["safe_state_confirmed"])
            self.assertEqual(fake.word, wiring.safe_off_word)
            self.assertFalse(any(b.isChecked() for b in window._relay_btns))
            self.assertIsNone(self.store.pending())

    def test_loopback_failed_capture_and_failed_release_keep_recovery_pending(self):
        window, fake, wiring = self.sine_fixture()

        def fail_capture(*args):
            fake.dll.Get_Digout.side_effect = lambda device: wiring.axial_word
            raise AdwinError("Capture failed")

        fake.controller.get_data_long.side_effect = fail_capture
        window._combo_sig_coil.setCurrentIndex(1)
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.assertFalse(window._booted)
        self.assertFalse(window._btn_run_sig.isEnabled())
        self.assertFalse(window._outputs_owned())
        self.assertEqual(fake.word, wiring.safe_off_word)
        self.assertEqual(window._digout_state, wiring.axial_word)
        self.assertIsNotNone(self.store.pending())
        fake.dll.Get_Digout.side_effect = lambda device: fake.word

    def test_loopback_refuses_excess_coil_ramp_before_process_start(self):
        window, fake, wiring = self.sine_fixture()
        fake.controller.limits.trans_ramp_max = .25
        window._combo_sig_coil.setCurrentIndex(2)
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.assertIn("configured ramp limit", window._console.toPlainText())
        fake.controller.boot_board.assert_not_called()
        fake.dll.ADB_Start.assert_not_called()
        self.assertEqual(fake.word, wiring.safe_off_word)
        self.assertIsNone(self.store.pending())

    def test_loopback_full_range_forces_none_and_coil_limit_cannot_be_bypassed(self):
        window, fake, wiring = self.sine_fixture()
        window._combo_sig_coil.setCurrentIndex(1)
        self.assertEqual(window._spin_amp.maximum(), .8)
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.assertEqual(fake.word, wiring.axial_word)
        fake.controller.run_dense_loopback.reset_mock()
        window._spin_drive_limit.setValue(.4)
        self.assertEqual(window._spin_amp.maximum(), .4)
        with patch.object(window, "_confirm_full_range", return_value=True):
            window._combo_drive_mode.setCurrentIndex(1)
        self.assertEqual(window._drive_mode, comms.LIMITED_MODE)
        self.wait_for(lambda: not window._has_active_work())
        self.assertEqual(fake.word, wiring.safe_off_word)
        self.assertIsNone(self.store.pending())
        self.assertFalse(window._combo_sig_coil.isEnabled())
        self.assertEqual(window._combo_sig_coil.currentData(), "off")
        window._spin_amp.setValue(2.)
        window._run_sig()
        self.wait_for(lambda: not window._has_active_work())
        self.assertEqual(window._lbl_sig_status.text(), "Done.")
        self.assertEqual(fake.controller.run_dense_loopback.call_args.args[0].active_coil, "off")
        self.assertEqual(fake.word, wiring.safe_off_word)
        self.assertIsNone(self.store.pending())
        for mode, volts in [(comms.FULL_RANGE_MODE, .1), (comms.LIMITED_MODE, .81)]:
            worker = comms.SineLoopbackWorker(fake.controller, 5, volts, 1, 1000, 1, 1,
                                             active_coil="axial", drive_mode=mode, drive_limit_v=9.999)
            failures = []
            worker.failed.connect(failures.append)
            worker.run()
            self.assertTrue(failures)
        fake.controller.run_dense_loopback.assert_called_once()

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
