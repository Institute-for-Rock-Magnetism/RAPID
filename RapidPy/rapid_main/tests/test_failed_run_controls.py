"""After a run fails, Vacuum and DC Motors work without quitting RAPID."""
import unittest
from dataclasses import asdict
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets
import shiboken6

from rapid_main import app as app_module
from rapid_main.diagnostic_services import DCMotorBackendAdapter
from rapid_main.dialogs.dc_motors import DCMotorDialog
from rapid_main.dialogs.shutdown_procedure import ShutdownProcedure
from rapidpy_common.hardware import HardwareError
from rapidpy_common.hardware_safety import HardwareSafetyError
from tests import test_native_queue_window as window_fixture

RESOURCES = window_fixture.RESOURCES


class FailedRunControlsTests(window_fixture.NativeQueueWindowTests):
    """Runs only its own tests; the inherited ones already run in their module."""

    def setUp(self):
        super().setUp()
        _, self.mcc_writes, _ = self.use_mcc_vacuum()
        self.window._vacuum_backend = self.vacuum
        self.window._measurement_backend = self.backend
        self.asked = []
        self.answer = ''

        def ask(_parent, title, text, actions=()):
            self.asked.append((title, text, [key for key, _label in actions]))
            return self.answer
        self.enterContext(patch.object(app_module, 'ask_device_busy', ask))

    def wait_for(self, predicate, *, timeout=15):
        def settled():     # processEvents alone never deletes a closed window, as RAPID's event loop does
            QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
            return predicate()
        super().wait_for(settled, timeout=timeout)

    def fail_run(self):
        """The grip is on and the pump runs when the return to the cup fails, as on the instrument."""
        self.assertTrue(self.start(), self.window._sb_status.text())
        with patch.object(self.backend, 'return_queue_specimen',
                          side_effect=HardwareError('Native lift command did not verify completion')):
            self.window.cancel_queue_run('Return the specimen')
            self.wait_for(lambda: self.window._queue_command_thread is None)
        self.assertIsNotNone(self.window._queue_native_session)
        self.assertEqual(self.window._workflow_state, 'error')
        self.assertTrue(all(self.window._ownership.owner_of(item) == 'queue_workflow' for item in RESOURCES))

    def open_tool(self, launch, resource):
        launch()
        self.wait_for(lambda: resource in self.window._owned_dialogs)
        dialog = self.window._owned_dialogs[resource]
        self.addCleanup(lambda: dialog.close() if shiboken6.isValid(dialog) else None)
        return dialog

    def test_vacuum_opens_after_a_failed_run_and_switches_both_outputs_off(self):
        self.fail_run()
        token = self.store.pending()['token']
        self.mcc_writes.clear()
        lift = self.lift_serial()
        lift_moves = len(lift.writes)
        dialog = self.open_tool(self.window._launch_vacuum, 'vacuum')
        self.assertEqual(self.asked, [])
        self.assertEqual(self.mcc_writes, [])                 # opening the window releases nothing
        self.assertFalse(self.motor._connections)
        self.assertTrue(all(write.split()[1] in {b'3', b'12'} for write in lift.writes[lift_moves:]))
        self.assertEqual(self.store.pending()['token'], token)  # still waiting for its shutdown
        self.assertEqual(self.window._workflow_state, 'error')

        dialog._release_btn.click()
        self.wait_for(lambda: dialog._command_thread is None)
        self.assertEqual(self.mcc_writes, [(1, 6, False), (1, 5, False)])
        self.assertEqual(dialog._pump_state_lbl.text().lower().count('verified off'), 1)
        self.assertEqual(self.store.pending()['manual_vacuum_off']['status'], 'verified')

    def test_the_run_can_still_be_shut_down_after_the_vacuum_was_switched_off(self):
        self.fail_run()
        dialog = self.open_tool(self.window._launch_vacuum, 'vacuum')
        dialog._release_btn.click()
        self.wait_for(lambda: dialog._command_thread is None)
        dialog.close()
        self.wait_for(lambda: 'vacuum' not in self.window._owned_dialogs)
        with patch.object(ShutdownProcedure, 'ask', return_value='shutdown'), \
                patch.object(QtWidgets.QMessageBox, 'open', lambda *_: None):
            self.assertTrue(self.window.shutdown_interrupted_queue(), self.window._sb_status.text())
            self.wait_for(lambda: self.window._queue_command_thread is None)
        self.assertIsNone(self.store.pending(), self.window._sb_status.text())
        self.assertTrue(all(self.window._ownership.owner_of(item) is None for item in RESOURCES))

    def test_a_connection_that_will_not_close_keeps_the_run_and_can_be_retried(self):
        self.fail_run()
        client = next(iter(self.motor._connections.values()))
        with patch.object(client, 'disconnect', side_effect=OSError('port stuck')):
            self.window._launch_vacuum()
            self.wait_for(lambda: bool(self.asked))
        self.assertIn('port stuck', self.asked[0][1])
        self.assertIsNotNone(self.window._queue_native_session)
        self.assertNotIn('vacuum', self.window._owned_dialogs)
        self.assertTrue(all(self.window._ownership.owner_of(item) == 'queue_workflow' for item in RESOURCES))
        self.open_tool(self.window._launch_vacuum, 'vacuum')

    def test_a_running_queue_is_never_interrupted(self):
        self.assertTrue(self.start(), self.window._sb_status.text())
        self.assertTrue(self.window._queue_active)
        before = len(self.commands), list(self.mcc_writes)
        for launch in (self.window._launch_vacuum, self.window._launch_dc_motors):
            launch()
        self.assertEqual([keys for _title, _text, keys in self.asked], [['run'], ['run']])
        self.assertEqual((len(self.commands), self.mcc_writes), before)
        self.assertTrue(self.window._queue_active)
        self.assertEqual(self.window._owned_dialogs, {})

    def test_other_tools_stay_shut_and_offer_the_shutdown(self):
        self.fail_run()
        self.window._launch_squid()
        self.assertEqual(self.asked[-1][2], ['fix'])
        self.assertIsNotNone(self.window._queue_native_session)

    def motors(self):
        backend = DCMotorBackendAdapter.__new__(DCMotorBackendAdapter)
        with patch('rapidpy_common.hardware_safety.default_safety_path', return_value=self.store.path):
            backend.__init__(port='COM5', baud=57600, config=self.backend._config)
        self.window._dc_motor_backend = backend
        return backend

    def test_dc_motors_stop_and_raise_only_while_the_run_is_open(self):
        backend = self.motors()
        self.assertFalse(backend.can_control_stopped_queue)
        self.fail_run()
        token = self.store.pending()['token']
        with self.assertRaises(HardwareError):   # the live run still owns the station
            backend.connect('COM5', 57600)
        dialog = self.open_tool(self.window._launch_dc_motors, 'changer')
        self.assertIsInstance(dialog, DCMotorDialog)
        self.assertTrue(backend.can_control_stopped_queue)
        self.assertTrue(dialog.connect_btn.isEnabled())

        moved, client = [], backend._client
        backend._connected = True
        with patch.object(type(client), 'is_connected', True), \
                patch.object(backend, '_observe_stopped', side_effect=lambda names, seen, phase: seen.append(
                    dict(phase=phase, axes={name: [dict(position_raw=0)] for name in names}))), \
                patch.object(client, 'home_to_top', side_effect=lambda axis: moved.append(axis.name) or SimpleNamespace(
                    success=True, final_position=0, target=0)):
            dialog._connected = True
            dialog._refresh_connection_state()
            self.assertEqual(dialog.recover_stop_btn.text(), 'Stop All Motors')
            self.assertTrue(dialog.recover_stop_btn.isEnabled() and dialog.home_top_btn.isEnabled())
            self.assertFalse(dialog.move_btn.isEnabled() or dialog.pickup_btn.isEnabled()
                             or dialog.home_xy_btn.isEnabled())
            self.assertEqual(set(backend.recover_stop()), set(backend.available_axes()))
            self.assertEqual(moved, [])
            backend.home_to_top()
            self.assertEqual(moved, ['UpDown'])
            with self.assertRaisesRegex(HardwareError, 'Shut down the stopped run'):
                backend.move_motor('Changer (X)', target=1000, speed=1000)
            with patch.object(backend, '_observe_stopped', side_effect=HardwareError('still moving')):
                with self.assertRaisesRegex(HardwareError, 'still moving'):
                    backend.home_to_top()
            self.assertEqual(moved, ['UpDown'])     # never raised past an axis that has not stopped
        backend._connected = dialog._connected = False
        self.assertEqual(self.store.pending()['token'], token)

        saved = asdict(backend._axes['Up/Down'])
        backend._axes['Up/Down'].address = saved['address'] + 1
        self.assertFalse(backend.can_control_stopped_queue)     # different wiring is refused
        backend._axes['Up/Down'].address = saved['address']

    def test_switch_closes_the_other_window_before_opening_the_new_one(self):
        first = QtWidgets.QDialog
        self.window._run_owned_dialog('changer', 'dc_motors_panel', lambda owner: first(owner), modal=False)
        held = self.window._owned_dialogs['changer']
        seen = []

        def build(owner):
            seen.append(self.window._ownership.owner_of('changer'))
            return QtWidgets.QDialog(owner)
        self.window._run_owned_dialog('changer', 'tray_survey_panel', build, modal=False)
        self.assertEqual(self.asked[-1][2], ['switch', 'show'])
        self.assertIs(self.window._owned_dialogs['changer'], held)
        self.answer = 'switch'
        self.window._run_owned_dialog('changer', 'tray_survey_panel', build, modal=False)
        self.wait_for(lambda: bool(seen))
        self.assertEqual(seen, ['tray_survey_panel'])
        self.assertFalse(shiboken6.isValid(held))
        self.window._owned_dialogs['changer'].close()


# Keep the inherited fixture without repeating its module's tests.
for _name in dir(window_fixture.NativeQueueWindowTests):
    if _name.startswith('test_') and _name not in vars(FailedRunControlsTests):
        setattr(FailedRunControlsTests, _name, None)


if __name__ == '__main__':
    unittest.main()
