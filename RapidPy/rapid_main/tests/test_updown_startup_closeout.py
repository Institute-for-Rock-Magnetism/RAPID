import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtWidgets

from rapidpy_common import safety_ui
from rapidpy_common.hardware import MoveResult
from rapidpy_common.hardware_safety import HardwareSafetyStore
from rapidpy_common.vacuum_diagnostic_safety import vacuum_binding
from updown_control import app as lift
from tests.af_fakes import other_process


class CloseProbe(QtWidgets.QWidget):
    def __init__(self, lifecycle):
        super().__init__()
        self.accepted = False
        self.messages = []
        self._resume_after_close_cancel = Mock()
        self.banner = safety_ui.SafetyBanner(self)
        self.guard = lift._UpDownCloseoutGuard(self, lifecycle, banner=self.banner, log=self.messages.append)

    def closeEvent(self, event):
        self.guard.handle_close(event)
        self.accepted = event.isAccepted()


class UpDownStartupCloseoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = HardwareSafetyStore(self.root / 'safety.json')
        self.motor = Mock(is_connected=False)
        self.motor.open_for_stop.side_effect = self.attach_lift
        self.motor.read_registers.return_value = (1000, 0)
        self.motor.move_motor.return_value = MoveResult(1000, 1000, True)
        profile = lift._load_settings_profile(lift.DEFAULT_SETTINGS_PATH)
        with patch.object(lift, 'MotorSerialClient', return_value=self.motor):
            self.controller = lift.UpDownController(profile, safety_store=self.store)
        self.vacuum = Mock(is_connected=False, is_enabled=False, _port='', _baud=9600,
                           mcc_bindings=None, acknowledgements=[])
        self.vacuum.connect.side_effect = self.attach_vacuum
        self.vacuum.set_enabled.side_effect = self.set_vacuum
        self.squid = Mock()
        self.stop = Mock(return_value=True)
        self.lifecycle = lift.UpDownSafety(self.controller, self.vacuum, self.squid, stop_workers=self.stop)
        self.addCleanup(self.lifecycle.session._release)

    def attach_lift(self, port, *, baudrate):
        # An independent store cannot claim the instrument during attachment.
        with self.assertRaisesRegex(RuntimeError, 'Another process'):
            with HardwareSafetyStore(self.store.path).operation_lease():
                self.fail('Recovery opened the lift without holding the station.')
        self.motor.is_connected = True

    def attach_vacuum(self, port, *, baudrate):
        self.vacuum._port, self.vacuum._baud = port, baudrate
        self.vacuum.is_connected = True

    def set_vacuum(self, enabled):
        self.vacuum.is_enabled = enabled
        self.vacuum.acknowledgements.append({'command': 'enable' if enabled else 'disable', 'reply': 'ACK'})

    def motion_record(self):
        return self.store.begin('motion_diagnostic', {'action': 'measurement_z_scan'},
                                self.controller.safety_profile('COM5'))

    def vacuum_record(self):
        return self.store.begin('station_diagnostic', {'action': 'updown_vacuum_hold'}, {
            'helper': lift.APP_ID,
            'resources': {'vacuum': vacuum_binding(self.vacuum, 'COM2', 4800),
                          'lift': self.controller.safety_profile('COM5')},
        })

    def wait_for(self, predicate):
        deadline = time.monotonic() + 3
        while not predicate() and time.monotonic() < deadline:
            QtCore.QCoreApplication.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_startup_recovers_original_motion_once_without_setup_or_homing(self):
        self.motion_record()
        runner = safety_ui.LifecycleRunner()
        results = []
        caller = threading.get_ident()
        runner.finished.connect(results.append)

        def run():
            return threading.get_ident(), self.lifecycle.check(self.lifecycle.startup)

        self.assertTrue(runner.start(run))
        self.wait_for(lambda: bool(results))
        worker, result = results[0]
        self.assertNotEqual(worker, caller)
        self.assertTrue(result.ok)
        self.assertIn('Lift stop verified. Vacuum was left as it was.', result.message)
        self.assertTrue(self.lifecycle.startup().ok)
        self.motor.open_for_stop.assert_called_once_with('COM5', baudrate=57600)
        self.motor.stop.assert_called_once_with(self.controller.profile.updown_axis)
        self.motor.connect.assert_not_called()
        self.motor.home_to_top.assert_not_called()
        self.vacuum.set_enabled.assert_not_called()
        self.assertIsNone(self.store.pending())

    def test_startup_recovers_original_vacuum_only_after_lift_is_verified(self):
        self.vacuum_record()
        original_set = self.vacuum.set_enabled.side_effect

        def release(enabled):
            self.assertFalse(enabled)
            self.assertEqual(self.motor.read_registers.call_count, 2)
            original_set(enabled)

        self.vacuum.set_enabled.side_effect = release
        result = self.lifecycle.check(self.lifecycle.startup)
        self.assertTrue(result.ok)
        self.assertEqual(result.message, 'Lift stop verified. Vacuum off acknowledged.')
        self.vacuum.connect.assert_called_once_with('COM2', baudrate=4800)
        self.vacuum.set_enabled.assert_called_once_with(False)
        self.motor.connect.assert_not_called()
        self.assertIsNone(self.store.pending())

    def test_live_owner_blocks_startup_and_vacuum_or_motor_recovery(self):
        with other_process("adwin_comms") as (owner, _):
            self.store.begin("af_diagnostic", {"action": "manual_output"}, {})
            result = self.lifecycle.startup()
            self.assertEqual(result.kind, "live")
            self.assertIn(f"(PID {owner['pid']})", result.message)
            self.assertFalse(self.lifecycle.prepare_lift_output().ok)
            self.assertFalse(self.lifecycle.recover_now().ok)
            self.assertEqual(self.motor.mock_calls + self.vacuum.mock_calls + self.squid.mock_calls, [])

    def test_foreign_record_names_app_and_control_without_hardware_calls(self):
        token = self.store.begin('pulse', {}, {})
        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        banner = safety_ui.SafetyBanner(window)
        result = self.lifecycle.startup()
        banner.show_status(result)
        self.assertFalse(banner.isHidden())
        self.assertTrue(banner.recover_button.isHidden())
        self.assertIn('Open RAPID and use Treatment Recovery', banner.label.text())
        self.assertFalse(self.lifecycle.prepare_output().ok)
        self.assertEqual(self.motor.mock_calls + self.vacuum.mock_calls + self.squid.mock_calls, [])
        self.assertEqual(self.store.pending()['token'], token)

    def test_prepare_output_releases_previous_hold_and_preserves_joint_motion(self):
        self.motor.is_connected = True
        self.controller._port = 'COM5'
        self.attach_vacuum('COM2', baudrate=9600)
        self.lifecycle.command_vacuum(True)
        self.assertEqual(self.store.pending()['plan']['owner_app'], lift.APP_ID)
        self.assertTrue(self.lifecycle.prepare_lift_output().ok)
        self.controller.move_to_raw(1000, 10)
        self.vacuum.set_enabled.assert_called_once_with(True)

        result = self.lifecycle.check(self.lifecycle.prepare_output)
        self.assertTrue(result.ok)
        self.assertEqual(result.message, 'Lift stop verified. Vacuum off acknowledged.')
        self.assertIsNone(self.store.pending())
        self.lifecycle.command_vacuum(True)
        self.assertEqual([call.args for call in self.vacuum.set_enabled.call_args_list], [(True,), (False,), (True,)])

    def test_failed_startup_keeps_pending_and_button_retries_explicitly(self):
        token = self.motion_record()
        self.motor.open_for_stop.side_effect = OSError('Port unavailable')
        result = self.lifecycle.startup()
        self.assertFalse(result.ok)
        self.assertTrue(result.can_recover)
        self.assertIn('Connect the original lift controller on COM5', result.message)
        self.assertFalse(self.lifecycle.startup().ok)
        self.motor.open_for_stop.assert_called_once()
        self.assertEqual(self.store.pending()['token'], token)
        self.motor.stop.assert_not_called()

        window = QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        banner = safety_ui.SafetyBanner(window)
        banner.show_status(result)
        self.assertFalse(banner.recover_button.isHidden())
        retry = Mock(wraps=self.lifecycle.recover_now)
        banner.recover_requested.connect(retry)
        self.motor.open_for_stop.side_effect = self.attach_lift
        banner.recover_button.click()
        retry.assert_called_once()
        self.assertIsNone(self.store.pending())

    def test_failed_lift_readback_keeps_vacuum_held(self):
        token = self.vacuum_record()
        self.motor.read_registers.return_value = (1000, 1)
        result = self.lifecycle.startup()
        self.assertFalse(result.ok)
        self.assertIn('Lift stop unverified. Vacuum off unverified on COM2.', result.message)
        self.vacuum.set_enabled.assert_not_called()
        self.assertEqual(self.store.pending()['token'], token)

    def test_record_replacement_before_attachment_refuses_all_io(self):
        self.motion_record()
        expected = self.store.pending()
        with patch.object(self.store, 'pending', return_value={**expected, 'token': '0' * 32}):
            with self.assertRaisesRegex(RuntimeError, 'unfinished operation changed'):
                self.lifecycle._recover_own(expected)
        self.assertEqual(self.motor.mock_calls + self.vacuum.mock_calls, [])

    def test_changed_lift_settings_prevent_recovery_attachment(self):
        token = self.vacuum_record()
        self.controller.profile.updown_axis.address += 1
        result = self.lifecycle.startup()
        self.assertFalse(result.ok)
        self.assertIn('Restore the original lift settings for COM5', result.message)
        self.assertEqual(self.motor.mock_calls + self.vacuum.mock_calls, [])
        self.assertEqual(self.store.pending()['token'], token)

    def test_standalone_stop_check_journals_its_owner_before_writing(self):
        self.motor.is_connected = True
        self.controller._port = 'COM5'

        def stop(axis):
            self.assertEqual(self.store.pending()['plan'], {
                'action': 'verify_stopped_in_place', 'owner_app': lift.APP_ID,
            })

        self.motor.stop.side_effect = stop
        self.assertTrue(self.lifecycle.verify_lift().ok)
        self.motor.stop.assert_called_once()
        self.assertIsNone(self.store.pending())

    def test_close_waits_then_releases_and_disconnects(self):
        self.attach_vacuum('COM2', baudrate=9600)
        self.lifecycle.command_vacuum(True)
        calls = []
        gui_thread = threading.get_ident()

        def stop_workers():
            calls.append(('stop', threading.get_ident()))
            return len(calls) > 1

        def release(enabled):
            calls.append(('release', threading.get_ident()))
            self.set_vacuum(enabled)

        self.stop.side_effect = stop_workers
        self.vacuum.set_enabled.side_effect = release
        window = CloseProbe(self.lifecycle)
        self.addCleanup(window.deleteLater)
        event = QtGui.QCloseEvent()
        window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.wait_for(lambda: window.accepted)
        self.assertEqual(calls[:2], [('stop', gui_thread), ('stop', gui_thread)])
        self.assertEqual(calls[2][0], 'release')
        self.assertNotEqual(calls[2][1], gui_thread)
        self.assertIsNone(self.store.pending())
        self.motor.disconnect.assert_called_once()
        self.vacuum.disconnect.assert_called_once()
        self.squid.disconnect.assert_called_once()

    def test_close_failure_retries_then_closes_anyway_without_clearing_record(self):
        token = self.vacuum_record()
        self.motor.read_registers.return_value = (1000, 1)
        window = CloseProbe(self.lifecycle)
        self.addCleanup(window.deleteLater)
        with patch.object(safety_ui, 'ask_close_unverified', side_effect=['retry', 'close_anyway']) as ask:
            window.closeEvent(QtGui.QCloseEvent())
            self.wait_for(lambda: window.accepted)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(self.motor.stop.call_count, 2)
        self.assertIn('Closing anyway.', window.messages[0])
        self.assertEqual(self.store.pending()['token'], token)
        self.vacuum.set_enabled.assert_not_called()
        self.motor.disconnect.assert_not_called()
        self.vacuum.disconnect.assert_not_called()

    def test_close_reports_disconnect_errors(self):
        self.squid.disconnect.side_effect = OSError('Port still open')
        result = self.lifecycle.closeout()
        self.assertFalse(result.can_close)
        self.assertIn('SQUID disconnect failed. Port still open', result.message)

    def test_cancel_after_failed_release_keeps_connections_open(self):
        token = self.vacuum_record()
        self.motor.read_registers.return_value = (1000, 1)
        window = CloseProbe(self.lifecycle)
        self.addCleanup(window.deleteLater)
        with patch.object(safety_ui, 'ask_close_unverified', return_value='cancel'):
            window.closeEvent(QtGui.QCloseEvent())
            self.wait_for(lambda: window._resume_after_close_cancel.called)
        self.assertFalse(window.accepted)
        self.assertFalse(window.banner.recover_button.isHidden())
        self.assertEqual(self.store.pending()['token'], token)
        self.motor.disconnect.assert_not_called()
        self.vacuum.disconnect.assert_not_called()

    def test_settings_never_save_or_reuse_an_unpacked_ini_path(self):
        settings_file = self.root / 'settings.json'
        current_bundle = self.root / '_MEI123'
        previous_bundle_settings = self.root / '_MEI456' / 'Paleomag_v3.INI'
        station_settings = self.root / 'station' / 'Paleomag_v3.INI'
        with (patch.object(lift.sys, '_MEIPASS', str(current_bundle), create=True),
              patch.object(lift, 'station_data_directory', return_value=station_settings.parent) as station_dir):
            settings_file.write_text(json.dumps({'settings_path': str(previous_bundle_settings)}), encoding='utf-8')
            self.assertEqual(lift.load_settings(settings_file).settings_path, str(station_settings))
            settings = lift.UpDownSettings(settings_path=str(current_bundle / 'Paleomag_v3.INI'))
            lift.save_settings(settings, settings_file)
            station_dir.assert_called_with(lift.APP_ID)
        self.assertEqual(json.loads(settings_file.read_text(encoding='utf-8'))['settings_path'], str(station_settings))
