from contextlib import ExitStack
from dataclasses import asdict
import os
from pathlib import Path
import sys
import tempfile
from threading import Event, get_ident
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtWidgets

from af_clip_test import app as clip
from af_tuner import app as tuner
from RapidPy.af_tuner.af_safety import coil_limits, ramp_board
from rapidpy_common import af_diagnostic_safety, safety_ui
from rapidpy_common.adwin_af import AdwinError
from rapidpy_common.af_diagnostic_safety import station_profile
from rapidpy_common.hardware_safety import HardwareSafetyStore
from rapidpy_common.startup_closeout import APPS
from tests.af_fakes import confirmed_relay_wiring, other_process


class _AfLifecycleTests:
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"RAPID_ADWIN_PROCESS_FILE": ""}))
        self.enterContext(confirmed_relay_wiring())
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = HardwareSafetyStore(self.directory / "state.json")
        self.enterContext(patch.dict(os.environ, RAPID_SAFETY_STATE=str(self.store.path)))
        self.enterContext(patch.object(safety_ui, "ask_close_unverified", return_value="cancel"))
        original_font = self.app.font()
        self.addCleanup(self.app.setFont, original_font)
        font_path = Path("C:/Windows/Fonts/segoeui.ttf")
        if font_path.exists():
            font = QtGui.QFontDatabase.addApplicationFont(str(font_path))
            self.addCleanup(QtGui.QFontDatabase.removeApplicationFont, font)
        self.app.setFont(QtGui.QFont("Segoe UI", 10))

        for key in ("BACKEND_CONFIG_PATH", "COIL_CONFIG_PATH", *self.config_keys):
            self.enterContext(patch.object(self.module, key, self.directory / f"{key}.json"))
        self.backend = self.module.BackendConfig(process_file=str(self.directory / "missing.T91"), board_num=3)
        self.module.save_dataclass(self.module.BACKEND_CONFIG_PATH, self.backend)
        self.limits = coil_limits(self.module.CoilTuningConfig())
        self.controller = Mock()
        self.controller.set_af_relays.return_value = 1
        self.controller.get_digout.return_value = 1
        self.controller.test_version.return_value = 9
        self.controller.get_adc.return_value = 0.0
        self.factory = self.enterContext(patch.object(self.module, "AdwinAFController", side_effect=self.attach))

    def attach(self, *, board, limits):
        self.controller.board, self.controller.limits = board, limits
        return self.controller

    def begin(self, owner=None, *, action="relay_test", family="af_diagnostic"):
        plan = {"action": action, "owner_app": owner or self.module.APP_ID}
        profile = station_profile(SimpleNamespace(board=ramp_board(self.backend), limits=self.limits))
        return self.store.begin(family, plan, profile)

    def wait_for(self, condition):
        deadline = time.monotonic() + 8
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition())

    def show_window(self):
        window = self.module.MainWindow()
        self.addCleanup(self.dispose, window)
        self.factory.assert_not_called()
        window.show()
        self.wait_for(lambda: window._safety.started and not window._safety.running)
        return window

    def dispose(self, window):
        self.wait_for(lambda: window._worker_thread is None and not window._safety.running)
        window.hide()
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    def test_startup_recovers_own_record_once_off_gui_thread_without_probe_or_process_file(self):
        self.begin()
        threads = []
        self.controller.recover_safe_field.side_effect = lambda: threads.append(get_ident())

        window = self.show_window()
        self.assertIsNone(self.store.pending())
        self.assertEqual(self.store.read()["record"]["safe_state_confirmed"], True)
        self.assertEqual(window.status.text(), "Outputs verified off.")
        self.assertTrue(window._safety.banner.isHidden())
        window._safety.startup()
        self.controller.recover_safe_field.assert_called_once_with()
        self.controller.test_version.assert_not_called()
        self.controller.get_digout.assert_not_called()
        self.controller.boot_board.assert_not_called()
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0], get_ident())

    def test_another_live_copy_blocks_startup_controls_and_close_recovery(self):
        with other_process(self.module.APP_ID) as (owner, _):
            token = self.begin()
            window = self.show_window()
            self.assertIn(f"(PID {owner['pid']})", window._safety.banner.label.text())
            self.assertTrue(window._safety.banner.recover_button.isHidden())
            for button in (window.connect_btn, window.apply_relay_btn, window.relays_off_btn):
                self.assertFalse(button.isEnabled())
            window.close()
            self.wait_for(window.isHidden)
            self.factory.assert_not_called()
            self.assertEqual(self.store.pending()["token"], token)

    def test_foreign_record_routes_to_the_owner_on_startup_and_output_requests(self):
        token = self.begin(self.foreign_owner)
        name, control = APPS[self.foreign_owner]
        window = self.show_window()
        banner = window._safety.banner
        self.assertTrue(banner.isVisible())
        self.assertIn(f"Open {name} and use {control}", banner.label.text())
        self.assertIn(name, window.status.text())
        self.assertTrue(banner.recover_button.isHidden())
        window.apply_relay_btn.click()
        self.wait_for(lambda: not window._safety.running)
        window.relays_off_btn.click()
        self.wait_for(lambda: not window._safety.running)
        self.assertEqual(self.store.pending()["token"], token)
        self.factory.assert_not_called()
        self.assertEqual(self.controller.mock_calls, [])

    def test_prepare_output_recovers_an_unverified_release_before_relay_test(self):
        window = self.show_window()
        self.begin()
        steps = []

        def select_relay(*args, **kwargs):
            steps.append(self.store.pending()["plan"])
            return 1

        self.controller.recover_safe_field.side_effect = lambda: steps.append("verified off")
        self.controller.set_af_relays.side_effect = select_relay
        window._ctrl = self.attach(board=ramp_board(self.backend), limits=self.limits)
        window.apply_relay_btn.click()
        self.wait_for(lambda: not window._safety.running)
        # Recover the stale record, zero the field inside the journaled test,
        # select the coil, then verify outputs off when the test finishes.
        self.assertEqual(steps, ["verified off", "verified off",
                                 {"action": "relay_test", "owner_app": self.module.APP_ID, "coil": "axial"},
                                 "verified off"])
        self.assertIsNone(self.store.pending())

    def test_close_via_exit_verifies_pending_outputs_before_accepting(self):
        window = self.show_window()
        window._connect_backend()
        self.begin()
        exit_action = window._file_menu.actions()[0]
        exit_action.trigger()
        self.wait_for(window.isHidden)
        self.controller.recover_safe_field.assert_called_once_with()
        self.assertIsNone(self.store.pending())

    def test_close_failure_retry_and_close_anyway_keep_the_record(self):
        window = self.show_window()
        window._connect_backend()
        token = self.begin()
        self.controller.recover_safe_field.side_effect = AdwinError("Relay clear was not verified.")
        messages = []

        def decide(parent, message):
            self.assertIs(parent, window)
            self.assertTrue(window.isVisible())
            messages.append(message)
            return "retry" if len(messages) == 1 else "close_anyway"

        with patch.object(safety_ui, "ask_close_unverified", side_effect=decide):
            self.assertFalse(window.close())
            self.wait_for(window.isHidden)
        self.assertEqual(self.controller.recover_safe_field.call_count, 2)
        self.assertEqual(len(messages), 2)
        self.assertTrue(all("Relay clear was not verified" in message for message in messages))
        self.assertEqual(self.store.pending()["token"], token)

    def test_active_low_close_rejects_physical_zero_then_retries_with_safe_word(self):
        from tests.test_relay_wiring import FakeAdwin
        from rapidpy_common.relay_wiring import RelayWiring, save_relay_wiring
        save_relay_wiring(RelayWiring(active_low=(1, 2)).confirmed_in_tester())
        fake = FakeAdwin(ramp_board(self.backend))
        fake.controller.test_version = Mock(return_value=1)
        fake.controller.get_adc = Mock(return_value=0.)
        self.controller = fake.controller
        window = self.show_window()
        window._connect_backend()
        fake.dll.Get_Digout.side_effect = lambda dev: 0
        failures = []

        def retry(parent, message):
            failures.append((message, fake.word, self.store.pending()))
            fake.dll.Get_Digout.side_effect = lambda dev: fake.word
            return "retry" if len(failures) == 1 else "cancel"

        with patch.object(safety_ui, "ask_close_unverified", side_effect=retry):
            window.close()
            self.wait_for(lambda: window.isHidden() or len(failures) > 1)
        self.assertEqual(len(failures), 1, [item[0] for item in failures])
        message, word, pending = failures[0]
        self.assertIn("not verified", message)
        self.assertEqual(word, 6)
        self.assertIsNotNone(pending)
        self.assertTrue(window.isHidden())
        self.assertIsNone(self.store.pending())
        self.assertEqual(fake.word, 6)

    def test_idle_close_after_failed_reconnect_uses_original_board_without_boot(self):
        window = self.show_window()
        self.assertIn("controls OFF", window.relay_status.text())
        window._connect_backend()
        self.factory.side_effect = AdwinError("disconnected")
        window._connect_backend()
        self.assertIsNone(window._ctrl)
        window.close()
        self.wait_for(window.isHidden)
        self.controller.recover_safe_field.assert_called_once_with()
        self.controller.boot_board.assert_not_called()
        self.assertEqual(self.factory.call_count, 2)
        self.assertTrue(self.store.read()["record"]["safe_state_confirmed"])

    def test_changed_board_keeps_both_original_devices_for_closeout(self):
        window = self.show_window()
        first, second = Mock(), Mock()
        for controller in (first, second):
            controller.test_version.return_value = 9
            controller.get_digout.return_value = 0
            controller.get_adc.return_value = 0.
        def connect(*, board, limits):
            controller = first if board.board_num == 3 else second
            controller.board, controller.limits = board, limits
            return controller
        self.factory.side_effect = connect
        window._connect_backend()
        window.board_num.setValue(4)
        window._connect_backend()
        window.close()
        self.wait_for(window.isHidden)
        for controller in (first, second):
            controller.recover_safe_field.assert_called_once_with()
            controller.boot_board.assert_not_called()

    def test_never_connected_does_not_open_a_board_on_close_even_with_new_pending_record(self):
        window = self.show_window()
        token = self.begin()
        with patch.object(safety_ui, "ask_close_unverified", return_value="close_anyway") as ask:
            window.close()
            self.wait_for(window.isHidden)
        ask.assert_called_once()
        self.factory.assert_not_called()
        self.assertEqual(self.store.pending()["token"], token)

    def test_failed_startup_keeps_record_until_explicit_recovery(self):
        token = self.begin()
        self.controller.recover_safe_field.side_effect = AdwinError("ADwin error 2: timeout")
        boot = Mock()
        with patch.object(af_diagnostic_safety, "recover_af_diagnostic_by_boot", boot, create=True):
            window = self.show_window()
            window._safety.startup()
            self.controller.recover_safe_field.assert_called_once()
            boot.assert_not_called()
            self.assertEqual(self.store.pending()["token"], token)
            self.assertIn("ADwin does not answer. Recover now after it is powered and connected", window.status.text())
            self.assertTrue(window._safety.banner.recover_button.isVisible())
            self.controller.recover_safe_field.side_effect = None
            window._safety.banner.recover_button.click()
            self.wait_for(lambda: not window._safety.running)
            self.assertEqual(self.controller.recover_safe_field.call_count, 2)
            boot.assert_not_called()
            self.assertIsNone(self.store.pending())

    def test_boot_recovery_requires_an_explicit_recovery_request_and_confirmation(self):
        self.begin()
        self.controller.recover_safe_field.side_effect = AdwinError("ADwin error 2: timeout")

        def recover_by_boot(controller, *, store):
            controller.recover_safe_field.side_effect = None
            af_diagnostic_safety.recover_af_diagnostic(controller, store=store)

        with (patch.object(af_diagnostic_safety, "recover_af_diagnostic_by_boot",
                           side_effect=recover_by_boot, create=True) as boot,
              patch.object(QtWidgets.QMessageBox, "question",
                           return_value=QtWidgets.QMessageBox.StandardButton.Yes) as confirm):
            window = self.show_window()
            boot.assert_not_called()
            confirm.assert_not_called()
            window._safety.banner.recover_button.click()
            self.wait_for(lambda: not window._safety.running)
            boot.assert_called_once()
            confirm.assert_called_once()
            self.assertIsNone(self.store.pending())

    def test_changed_saved_profile_refuses_recovery_before_controller_creation(self):
        token = self.begin()
        self.backend.board_num += 1
        self.module.save_dataclass(self.module.BACKEND_CONFIG_PATH, self.backend)
        window = self.show_window()
        self.assertIn("Station settings changed since the unfinished operation; restore them in Settings Editor",
                      window.status.text())
        self.assertEqual(self.store.pending()["token"], token)
        self.factory.assert_not_called()

    def test_recovery_rechecks_the_token_and_owner_after_acquiring_the_lease(self):
        token = self.begin()
        competitor = Mock(board=ramp_board(self.backend), limits=self.limits)
        original_attach = self.factory.side_effect

        def replace_pending(**kwargs):
            with self.store.operation_lease():
                self.assertEqual(self.store.pending()["token"], token)
            af_diagnostic_safety.recover_af_diagnostic(competitor, store=self.store)
            with self.store.operation_lease():
                self.begin(self.foreign_owner)
            return original_attach(**kwargs)

        self.factory.side_effect = replace_pending
        window = self.show_window()
        self.controller.recover_safe_field.assert_not_called()
        self.assertNotEqual(self.store.pending()["token"], token)
        self.assertIn("operation changed", window.status.text())


class AfTunerLifecycleTests(_AfLifecycleTests, unittest.TestCase):
    module = tuner
    foreign_owner = "af_clip_test"
    config_keys = ("AUTOTUNE_CONFIG_PATH", "CLIP_CAPTURE_PATH")


class AfClipLifecycleTests(_AfLifecycleTests, unittest.TestCase):
    module = clip
    foreign_owner = "af_tuner"
    config_keys = ("CLIP_TEST_CONFIG_PATH",)

    def test_close_waits_for_worker_and_reports_its_failed_cleanup(self):
        window = self.show_window()
        capturing, settle = Event(), Event()
        stops = []

        def capture(_request, *, should_stop, **_kwargs):
            capturing.set()
            settle.wait(5)
            stops.append(should_stop())
            raise AdwinError("Clipping test stopped by user.")

        self.controller.run_dense_loopback.side_effect = capture
        self.controller.recover_safe_field.side_effect = AdwinError("Relay clear was not verified.")
        with patch.object(safety_ui, "ask_close_unverified", return_value="cancel") as ask:
            window.run_clip_btn.click()
            try:
                self.wait_for(capturing.is_set)
                self.assertFalse(window.close())
                self.assertTrue(window.isVisible())
                ask.assert_not_called()
            finally:
                settle.set()
            self.wait_for(lambda: ask.called and not window._safety.closeout.closing)
        self.assertEqual(stops, [True])
        self.assertIsNone(window._worker_thread)
        self.assertTrue(window.isVisible())
        self.assertIn("Relay clear was not verified", ask.call_args.args[1])
        self.assertEqual(self.controller.recover_safe_field.call_count, 2)
        self.assertEqual(self.store.pending()["plan"]["owner_app"], clip.APP_ID)
        self.assertTrue(window._safety.banner.recover_button.isEnabled())


class AfPackagedPathsTests(unittest.TestCase):
    def test_two_bundle_locations_produce_the_same_profile_for_both_apps(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            profiles = []
            for launch in ("bundle1", "bundle2"):
                bundle = base / launch
                folder = bundle / "VB6" / "ADwin"
                folder.mkdir(parents=True)
                process = folder / "sineout.T91"
                process.write_bytes(b"process")
                (folder / "ADwin9.btl").write_bytes(b"boot")
                with ExitStack() as stack:
                    stack.enter_context(patch.object(sys, "_MEIPASS", str(bundle), create=True))
                    stack.enter_context(patch.dict(os.environ, RAPID_STATION_DATA_DIR=str(base / "station"),
                                                   RAPID_ADWIN_PROCESS_FILE=str(process)))
                    for module in (tuner, clip):
                        board = ramp_board(module.BackendConfig(bin_folder=str(folder)))
                        self.assertNotIn(launch, str(board))
                        self.assertEqual(Path(board.process_file).read_bytes(), b"process")
                        self.assertEqual(Path(board.boot_file).read_bytes(), b"boot")
                        profiles.append(asdict(board))
            self.assertTrue(all(profile == profiles[0] for profile in profiles))
