import os
from pathlib import Path
import runpy
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets

from rapid_main import app as main_app
from rapid_main.af_clean_coils import CleanCoilsService
from rapid_main.config import AppConfig, VacuumConfig
from rapid_main.diagnostic_services import AfDemagBackendAdapter, VacuumBackendAdapter
from rapid_main.dialogs import irm_arm
from rapidpy_common.adwin_af import AdwinBoardConfig, AdwinCoilLimits
from rapidpy_common.hardware_safety import HardwareSafetyStore
from settings_editor.settings_editor import app as settings_app
from system_shell.system_shell import app as shell_app
from test_main_vacuum_safety import VacuumInterface
from tests.af_fakes import other_process


class MainStartupCloseoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = HardwareSafetyStore(self.root / "safety.json")
        environment = patch.dict(os.environ, {"RAPID_SAFETY_STATE": str(self.store.path)})
        environment.start()
        self.addCleanup(environment.stop)
        self._preserve_main_settings()

    def _preserve_main_settings(self):
        # Closing RAPID saves its window geometry; a saved geometry makes every
        # later test window show itself, so restore the suite's settings.
        settings = QtCore.QSettings(main_app._QSETTINGS_ORG, main_app._QSETTINGS_APP)
        saved = {key: settings.value(key) for key in settings.allKeys()}

        def restore():
            current = QtCore.QSettings(main_app._QSETTINGS_ORG, main_app._QSETTINGS_APP)
            current.clear()
            for key, value in saved.items():
                current.setValue(key, value)
            current.sync()

        self.addCleanup(restore)

    def wait_for(self, condition):
        deadline = time.monotonic() + 4
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 20)
            time.sleep(.005)
        self.assertTrue(condition())

    def main_window(self):
        config = AppConfig()
        config.general.nocomm = True
        with (patch.object(AppConfig, "load", return_value=config),
              patch.object(main_app.MainWindow, "_refresh_dashboard_diagnostics", lambda self: None)):
            window = main_app.MainWindow()
        window._confirm_shutdown = Mock(return_value=True)
        window._show_startup_guide_enabled = lambda: False
        self.addCleanup(self.dispose, window)
        return window

    def dispose(self, widget):
        widget.hide()
        widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    def clean_coils(self, window):
        controller = Mock(board=AdwinBoardConfig(), limits=AdwinCoilLimits())
        af = Mock(spec=AfDemagBackendAdapter, _cfg=window.config.af_demag, _controller=controller)
        af.is_connected.return_value = True
        window.config.general.nocomm = False
        window._af_demag_backend = af
        profile = CleanCoilsService(af, store=self.store)._profile()
        self.store.begin("af_diagnostic", {"action": "clean_coils", "owner_app": "rapid_main"}, profile)
        return af

    def show_and_audit(self, window):
        window.show()
        self.wait_for(lambda: window._startup_safety_started and not window._startup_safety_running)

    def test_live_rapid_process_blocks_clean_coils_startup_and_manual_admission(self):
        window = self.main_window()
        with other_process("rapid_main") as (owner, _):
            af = self.clean_coils(window)
            original = self.store.path.read_bytes()
            self.show_and_audit(window)
            self.assertIn(f"ADwin outputs are held by RAPID (PID {owner['pid']})",
                          window._safety_banner.label.text())
            self.assertTrue(window._safety_banner.recover_button.isHidden())
            self.assertFalse(window._diagnostics_menu.isEnabled())
            self.assertFalse(window._measurement.isEnabled())
            with self.assertRaisesRegex(main_app.DeviceOwnershipError, "held by RAPID"):
                window._check_device_admission("af_demag", "irm_panel")
            af.recover_field.assert_not_called()
            self.assertEqual(self.store.path.read_bytes(), original)

    def test_clean_coils_startup_verifies_once_off_gui_thread_and_closes(self):
        window = self.main_window()
        af = self.clean_coils(window)
        thread_ids = []
        af.recover_field.side_effect = lambda: thread_ids.append(threading.get_ident())
        self.show_and_audit(window)
        window._start_startup_safety()
        af.recover_field.assert_called_once()
        af.recover_cooler.assert_called_once()
        self.assertEqual(len(thread_ids), 1)
        self.assertNotEqual(thread_ids[0], threading.get_ident())
        self.assertIsNone(self.store.pending())
        self.assertTrue(self.store.read()["record"]["safe_state_confirmed"])
        self.assertFalse(window._safety_banner.isVisible())
        with patch.object(main_app, "ask_close_unverified") as ask:
            self.assertTrue(window.close())
        ask.assert_not_called()

    def test_idle_shutdown_retries_off_thread_and_does_not_reopen_hardware(self):
        window = self.main_window()
        threads = []
        def cutoff():
            threads.append(threading.get_ident())
            if len(threads) == 1:
                raise RuntimeError("Relay readback high")
        window._session_fields = Mock(verify_off=cutoff)
        with patch.object(main_app, "ask_close_unverified", return_value="retry") as ask:
            self.assertTrue(window.close())
        self.assertIn("Relay readback high", ask.call_args.args[1])
        self.assertEqual(len(threads), 2)
        self.assertNotIn(threading.get_ident(), threads)

    def test_session_failure_cancel_then_explicit_unverified_close(self):
        window = self.main_window()
        window._session_fields = Mock()
        window._session_fields.verify_off.side_effect = OSError("Board gone")
        with patch.object(main_app, "ask_close_unverified", side_effect=["cancel", "close_anyway"]):
            self.assertFalse(window.close())
            self.assertTrue(window.close())
        self.assertEqual(window._session_fields.verify_off.call_count, 2)

    def test_no_comm_cannot_discard_unverified_session_handles(self):
        window = self.main_window()
        window.config.general.nocomm = False
        fields = window._session_fields = Mock()
        fields.verify_off.side_effect = OSError("Gate still low")
        with (patch.object(window, "_operating_mode_change_blocker", return_value=""),
              patch.object(window, "_rebuild_diagnostic_backends") as rebuild,
              patch.object(window, "set_status") as status,
              patch.object(AppConfig, "save") as save):
            window._on_nocomm_toggled(True)
        fields.verify_off.assert_called_once_with()
        self.assertIn("Gate still low", status.call_args.args[0])
        self.assertIs(window._session_fields, fields)
        self.assertFalse(window.config.general.nocomm)
        rebuild.assert_not_called()
        save.assert_not_called()

    def test_foreign_startup_names_app_and_control_without_hardware_calls(self):
        window = self.main_window()
        window.config.general.nocomm = False
        window._af_demag_backend = Mock(spec=AfDemagBackendAdapter)
        self.store.begin("af_diagnostic", {"action": "clipping_scan"}, {"board": "fake"})
        original = self.store.path.read_bytes()
        self.show_and_audit(window)
        self.assertTrue(window._safety_banner.isVisible())
        self.assertIn("AF Clip Test and use Recover Outputs Off", window._safety_banner.label.text())
        self.assertFalse(window._safety_banner.recover_button.isVisible())
        self.assertFalse(window._af_demag_backend.mock_calls)
        self.assertEqual(self.store.path.read_bytes(), original)

    def test_treatment_banner_opens_irm_arm_without_automatic_recovery(self):
        window = self.main_window()
        window.config.general.nocomm = False
        window._launch_irm = Mock()
        self.store.begin("arm", {"owner_app": "rapid_main"}, {"board": "fake"})
        self.show_and_audit(window)
        self.assertIn("Zero Field", window._safety_banner.label.text())
        window._launch_irm.assert_not_called()
        window._safety_banner.recover_button.click()
        window._launch_irm.assert_called_once()
        self.assertIsNotNone(self.store.pending())

    def test_failed_recovery_remains_pending_after_close_retry_and_close_anyway(self):
        window = self.main_window()
        af = self.clean_coils(window)
        af.recover_field.side_effect = RuntimeError("Board did not confirm outputs off.")
        self.show_and_audit(window)
        window._start_startup_safety()
        af.recover_field.assert_called_once()
        self.assertIn("did not confirm", window._safety_banner.label.text())
        token = self.store.pending()["token"]
        with patch.object(main_app, "ask_close_unverified", side_effect=["retry", "close_anyway"]) as ask:
            self.assertTrue(window.close())
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(self.store.pending()["token"], token)
        af.recover_field.assert_called_once()

    def test_changed_board_configuration_skips_all_recovery_writes(self):
        window = self.main_window()
        af = self.clean_coils(window)
        af._controller.board.board_num = 2
        self.show_and_audit(window)
        self.assertIsNotNone(self.store.pending())
        self.assertIn("Station wiring/calibration changed", window._safety_banner.label.text())
        af.recover_field.assert_not_called()
        af.recover_cooler.assert_not_called()

    def test_no_comm_skips_recovery_even_with_a_connected_adapter(self):
        window = self.main_window()
        af = self.clean_coils(window)
        window.config.general.nocomm = True
        self.show_and_audit(window)
        self.assertIsNotNone(self.store.pending())
        self.assertTrue(window._safety_banner.recover_button.isVisible())
        af.is_connected.assert_called_once()  # Clean Coils fixture only
        af.recover_field.assert_not_called()

    def test_prepare_output_verifies_failed_vacuum_hold_before_starting_new_hold(self):
        vacuum = VacuumInterface()
        backend = VacuumBackendAdapter(VacuumConfig(port="COM2"))
        backend._safety_store = self.store
        with patch("rapid_main.diagnostic_services.VacuumController", return_value=vacuum):
            backend.connect()
        self.addCleanup(backend.recover_release)
        backend.set_pump(True)
        first = self.store.pending()["token"]
        vacuum.failure = True
        with self.assertRaisesRegex(RuntimeError, "off acknowledgement missing"):
            backend.set_pump(False)
        vacuum.failure = False
        backend.set_pump(True)
        self.assertEqual(vacuum.calls[-2:], [("output", False), ("output", True)])
        self.assertNotEqual(self.store.pending()["token"], first)
        self.assertEqual(self.store.pending()["plan"]["owner_app"], "rapid_main")

    def test_irm_arm_retry_calls_zero_field_and_failure_requires_an_explicit_close(self):
        manual = Mock()
        manual.reset.side_effect = RuntimeError("Zero field failed.")
        dialog = irm_arm.IrmArmDialog(manual_arm=manual)
        self.addCleanup(self.dispose, dialog)
        dialog.show()
        dialog._reset()
        self.wait_for(lambda: dialog._task is None)
        with patch.object(irm_arm, "ask_close_unverified", side_effect=["retry", "close_anyway"]) as ask:
            dialog.close()
            self.assertTrue(dialog.isVisible())
            self.wait_for(lambda: dialog._task is None and not dialog.isVisible())
        self.assertEqual(manual.reset.call_count, 2)
        self.assertEqual(ask.call_count, 2)

    def test_manual_dialog_direct_done_retries_cutoff_without_motion_reset(self):
        verify = Mock(side_effect=[OSError("gate low"), None])
        manual = Mock()
        dialog = irm_arm.IrmArmDialog(manual_arm=manual, verify_close=verify)
        self.addCleanup(self.dispose, dialog)
        dialog.show()
        with patch.object(irm_arm, "ask_close_unverified", return_value="retry") as ask:
            dialog.done(QtWidgets.QDialog.DialogCode.Accepted)
            self.wait_for(dialog.isHidden)
        ask.assert_called_once()
        self.assertEqual(verify.call_count, 2)
        manual.reset.assert_not_called()

    def test_parent_close_waits_for_the_irm_arm_worker_to_finish(self):
        window = self.main_window()
        self.show_and_audit(window)
        release = threading.Event()
        self.addCleanup(release.set)

        def exec_dialog(dialog):
            dialog.show()
            dialog._start_task(lambda: release.wait(2) and "Outputs verified off.")
            self.assertFalse(window.close())
            self.assertTrue(window.isVisible())
            self.assertTrue(dialog._cancel.is_set())
            release.set()
            self.wait_for(lambda: dialog._task is None and not dialog.isVisible())

        with patch.object(irm_arm.IrmArmDialog, "exec", new=exec_dialog):
            window._launch_irm()
        self.wait_for(lambda: not window.isVisible())
        self.assertFalse(window._ownership.is_owned("irm"))

    def test_frozen_settings_dialogs_default_to_station_data(self):
        station = self.root / "station"
        with (patch.dict(os.environ, RAPID_STATION_DATA_DIR=str(station)),
              patch.object(sys, "frozen", True, create=True),
              patch.object(sys, "executable", str(self.root / "version/RapidPySettingsEditor.exe"))):
            editor = runpy.run_path(settings_app.__file__)
            default = station / "VB6/Defaults.ini"
            self.assertEqual(editor["DEFAULT_INI_PATH"], default)
            self.assertTrue(default.parent.is_dir())
            window = editor["MainWindow"]()
            self.addCleanup(self.dispose, window)
            with (patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=("", "")) as opened,
                  patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=("", "")) as saved):
                window._open_ini()
                self.assertEqual(opened.call_args.args[2], str(default.parent))
                window._save_as()
                self.assertEqual(saved.call_args.args[2], str(default))
                window._export_json()
                window._import_json()
                for dialog in (opened, saved):
                    self.assertEqual(dialog.call_args.args[2], str(default.with_suffix(".json")))

    def test_frozen_system_shell_launches_sibling_with_station_workspace(self):
        station = self.root / "station"
        version = self.root / "versions/build"
        version.mkdir(parents=True)
        target = version / "RapidPyADWin.exe"
        target.touch()
        with (patch.dict(os.environ, RAPID_STATION_DATA_DIR=str(station)),
              patch.object(sys, "frozen", True, create=True),
              patch.object(sys, "executable", str(version / "RapidPySystemShell.exe")),
              patch.object(shell_app.subprocess, "Popen") as launch):
            window = shell_app.MainWindow()
            self.addCleanup(self.dispose, window)
            window._launch("adwin_comms", target.name)
            launch.assert_called_once_with([str(target)], cwd=str(station))
            self.assertTrue(station.is_dir())

    def test_shell_routes_xyz_and_preserves_the_original_owner_of_legacy_work(self):
        panels = {spec.app_dir: spec.executable for _, _, specs in shell_app._PANEL_GROUPS for spec in specs}
        self.assertEqual(panels["xyz_control"], "RapidPyXYZ.exe")
        self.assertTrue({"changer_xy_control", "updown_control"}.isdisjoint(panels))
        window = shell_app.MainWindow()
        self.addCleanup(self.dispose, window)
        with patch.object(window, "_launch") as launch:
            self.store.begin("motion_diagnostic", {"owner_app": "xyz_control"}, {})
            with patch.object(sys, "frozen", True, create=True):
                window._open_pending_app()
            launch.assert_called_once_with("xyz_control", "RapidPyXYZ.exe")
            launch.reset_mock()
            for owner in ("changer_xy_control", "updown_control"):
                store = HardwareSafetyStore(self.root / f"{owner}.json")
                store.begin("motion_diagnostic", {"owner_app": owner}, {})
                with patch.dict(os.environ, RAPID_SAFETY_STATE=str(store.path)):
                    with patch.object(sys, "frozen", True, create=True):
                        window._open_pending_app()
                        self.assertTrue(window._safety_banner.recover_button.isHidden())
                        self.assertIn("original version", window._safety_banner.label.text())
                        launch.assert_not_called()
                    window._open_pending_app()
                    launch.assert_called_once_with(owner, "")
                    launch.reset_mock()
                    self.assertEqual(store.pending()["plan"]["owner_app"], owner)

    def test_settings_warns_before_save_and_keeps_the_pending_record(self):
        self.store.begin("af_diagnostic", {"action": "auto_tune_sweep"}, {"board": "fake"})
        original = self.store.path.read_bytes()
        with patch.object(settings_app, "DEFAULT_INI_PATH", self.root / "absent.ini"):
            window = settings_app.MainWindow()
        self.addCleanup(self.dispose, window)
        window.show()
        self.assertIn("AF Tuner's unfinished operation", window._safety_banner.label.text())
        self.assertFalse(window._safety_banner.recover_button.isVisible())
        target = self.root / "station.ini"
        with patch.object(settings_app, "save_ini_document", wraps=settings_app.save_ini_document) as save:
            self.assertTrue(window._save_document_to(target))
        save.assert_called_once()
        self.assertTrue(target.is_file())
        self.assertEqual(self.store.path.read_bytes(), original)

    def test_shell_uses_existing_launch_path_and_reports_start_failure(self):
        self.store.begin("af_diagnostic", {"action": "explicit_board_boot"}, {"board": "fake"})
        window = shell_app.MainWindow()
        self.addCleanup(self.dispose, window)
        window.show()
        self.assertIn("Recover Outputs Off", window._safety_banner.label.text())
        with patch.object(window, "_launch_target", wraps=window._launch_target) as target, patch.object(
            shell_app.subprocess, "Popen", side_effect=OSError("Access denied")
        ) as popen:
            window._safety_banner.recover_button.click()
        target.assert_called_once_with("adwin_comms", "RapidPyADWin.exe")
        popen.assert_called_once()
        self.assertIn("Could not open ADwin Communication Tester", window.statusBar().currentMessage())
        self.assertIsNotNone(self.store.pending())
