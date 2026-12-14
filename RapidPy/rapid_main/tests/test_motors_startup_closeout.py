"""Exercise both standalone motor controls without opening hardware or starting an app."""

from dataclasses import asdict
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, get_ident
import time
import unittest
from unittest.mock import patch

from PySide6 import QtGui, QtTest, QtWidgets

from changer_xy_control.changer_xy_control import app as changer
from dc_motor_control.dc_motor_control import app as dc
from rapidpy_common import safety_ui
from rapidpy_common.hardware import MoveResult
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore
from rapidpy_common.startup_closeout import APPS
from tests.af_fakes import other_process


class FakeMotor:
    def __init__(self, store, calls):
        self.store = store
        self.calls = calls
        self.port = ""
        self.is_connected = False
        self.config = None

    def connect(self, port, *, baudrate):
        self.calls.append(("connect", port, baudrate))
        self.port, self.is_connected = port, True

    def open_for_stop(self, port, *, baudrate):
        self.calls.append(("open_for_stop", port, baudrate, get_ident()))
        if port in self.unavailable:
            raise OSError("Port unavailable")
        self.port, self.is_connected = port, True

    def disconnect(self):
        if self.is_connected:
            self.calls.append(("disconnect", self.port))
        self.is_connected = False

    def stop(self, axis):
        self.calls.append(("stop", self.port, axis.address))
        if self.fail_stop.is_set():
            raise HardwareSafetyError("Stop acknowledgement missing.")

    def halt(self, axis):
        self.calls.append(("halt", self.port, axis.address))

    def read_registers(self, axis, registers):
        self.calls.append(("verify", self.port, axis.address, registers))
        return (42, 0)

    def read_position(self, _axis):
        return 42

    def check_internal_status(self, _axis, _bit):
        return 1

    def read_telemetry(self, _axis):
        return None

    def turning_motor_spin(self, axis, *, speed_rps, duration_s):
        saved = self.store.pending()
        self.calls.append(("spin", axis.name, speed_rps, duration_s, saved["plan"]))
        return MoveResult(42, 0, True)

    def wait_for_motor_stop(self, axis, *, timeout_s):
        saved = self.store.pending()
        self.calls.append(("wait_for_stop", axis.name, timeout_s, saved["plan"]))

    def move_motor(self, axis, target, *_args, **_kwargs):
        saved = self.store.pending()
        self.calls.append(("move", axis.name, saved["plan"], saved["profile"]))
        if self.move_entered is not None:
            self.move_entered.set()
            deadline = time.monotonic() + 2
            while not self._motion_cancel_check() and time.monotonic() < deadline:
                time.sleep(.005)
            if not self._motion_cancel_check():
                raise AssertionError("Close did not cancel the motor command.")
            self.calls.append(("cancel", axis.name))
            raise HardwareSafetyError("Motor command cancelled.")
        return MoveResult(target, target, True)


class MotorLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def wait_for(self, predicate):
        deadline = time.monotonic() + 10
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def window(self, module):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        store = HardwareSafetyStore(root / "hardware_safety.json")
        calls, fail_stop, unavailable = [], Event(), set()

        def create(*args, **kwargs):
            client = FakeMotor(store, calls)
            client.fail_stop = fail_stop
            client.unavailable = unavailable
            client.move_entered = None
            return client

        self.enterContext(patch.dict("os.environ", RAPID_SAFETY_STATE=str(store.path)))
        self.enterContext(patch.object(module, "MotorSerialClient", side_effect=create))
        if module is changer:
            settings = root / "changer.ini"
            settings.write_text("[MotorPrograms]\nMotorIDUpDown=19\n", encoding="utf-8")
            config = changer.AppConfig(settings_path=str(settings), updown_disabled=True)
            config_path = root / "config.json"
            config_path.write_text(json.dumps(asdict(config)), encoding="utf-8")
            self.enterContext(patch.object(changer, "CONFIG_PATH", config_path))
            self.enterContext(patch.object(changer.list_ports, "comports", return_value=[]))
        else:
            self.enterContext(patch.object(dc, "pg", None))
        window = module.MainWindow()
        self.addCleanup(self.dispose, window)
        motors = window.controller.motors if module is changer else window._motors
        return window, motors, store, calls, fail_stop, unavailable

    def dispose(self, window):
        if isinstance(window, dc.MainWindow):
            window._plot_timer.stop()
            window._telemetry_thread.stop_monitoring()
            self.assertTrue(window._telemetry_thread.wait(5000))
        else:
            window._poll_timer.stop()
        window.deleteLater()
        QtTest.QTest.qWait(1)

    def startup(self, window):
        window.showEvent(QtGui.QShowEvent())  # Simulate the event without mapping the window.
        self.wait_for(lambda: window._safety_ready and not window._safety_busy)

    def close_window(self, window):
        event = QtGui.QCloseEvent()
        window.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.wait_for(lambda: window._closeout._confirmed)

    @staticmethod
    def begin(motors, store, bindings, *, owner=None):
        owner = owner or motors.app_id
        profile = {
            "helper": owner, "baud": motors.BAUD,
            "axes": {name: {**asdict(motors.axes[name]), "port": port} for name, port in bindings.items()},
        }
        plan = {"action": "home_test", "helper": owner, "owner_app": owner, "axes": list(bindings)}
        return store.begin("motion_diagnostic", plan, profile)

    @staticmethod
    def connect(window, module):
        if module is changer:
            window._connect_port("x")
        else:
            window._connect()

    def test_startup_recovers_original_ports_once_and_attempts_other_axes_after_port_failure(self):
        for module, bindings in ((changer, {"x": "COM41", "updown": "COM42"}),
                                 (dc, {"Turning": "COM41", "Up/Down": "COM42"})):
            with self.subTest(app=module.__name__):
                window, motors, store, calls, _, unavailable = self.window(module)
                token = self.begin(motors, store, bindings)
                unavailable.add("COM41")
                self.startup(window)
                if module is changer:
                    self.assertTrue(window._xy_only_mode_enabled())
                self.assertEqual(store.pending()["token"], token)
                self.assertEqual([call[1] for call in calls if call[0] == "open_for_stop"], ["COM41", "COM42"])
                self.assertTrue(all(call[3] != get_ident() for call in calls if call[0] == "open_for_stop"))
                self.assertIn(("stop", "COM42", motors.axes[next(reversed(bindings))].address), calls)
                self.assertFalse(window._safety_banner.recover_button.isHidden())
                window.showEvent(QtGui.QShowEvent())
                QtTest.QTest.qWait(10)
                self.assertEqual(sum(call[0] == "open_for_stop" for call in calls), 2)
                unavailable.clear()
                window._safety_banner.recover_button.click()
                self.wait_for(lambda: not window._safety_busy)
                self.assertIsNone(store.pending())
                self.assertEqual(store.read()["token"], token)
                self.assertTrue(window._safety_banner.isHidden())
                self.assertFalse(any(call[0] in {"connect", "move"} for call in calls))
                self.close_window(window)

    def test_startup_recovers_own_record_without_operator_input(self):
        for module, names in ((changer, ("x", "y")), (dc, ("Turning", "Up/Down"))):
            with self.subTest(app=module.__name__):
                window, motors, store, calls, _, _ = self.window(module)
                token = self.begin(motors, store, dict(zip(names, ("COM41", "COM42"))))
                self.startup(window)
                self.assertIsNone(store.pending())
                self.assertEqual(store.read()["token"], token)
                self.assertEqual(sum(call[0] == "open_for_stop" for call in calls), 2)
                self.assertTrue(window._safety_banner.isHidden())
                self.close_window(window)

    def test_live_owner_keeps_motor_controls_disabled(self):
        for module in (changer, dc):
            with self.subTest(app=module.__name__), other_process("adwin_comms") as (owner, _):
                window, _, store, calls, _, _ = self.window(module)
                store.begin("af_diagnostic", {"action": "manual_output"}, {})
                window.showEvent(QtGui.QShowEvent())
                self.wait_for(lambda: not window._safety_banner.isHidden())
                self.assertIn(f"(PID {owner['pid']})", window._safety_banner.label.text())
                control = window._workspace if module is changer else window.connect_btn
                self.assertFalse(control.isEnabled())
                self.close_window(window)
                self.assertEqual(calls, [])

    def test_foreign_banner_names_app_and_control_and_blocks_connection(self):
        for module, name, owner in ((changer, "x", "dc_motor_control"), (dc, "Turning", "changer_xy_control")):
            with self.subTest(app=module.__name__):
                window, motors, store, calls, _, _ = self.window(module)
                self.begin(motors, store, {name: "COM41"}, owner=owner)
                self.startup(window)
                self.connect(window, module)
                self.wait_for(lambda: not window._safety_busy)
                self.assertEqual(calls, [])
                self.assertFalse(window._safety_banner.isHidden())
                self.assertTrue(window._safety_banner.recover_button.isHidden())
                for text in APPS[owner]:
                    self.assertIn(text, window._safety_banner.label.text())
                self.close_window(window)
                self.assertEqual(calls, [])

    def test_xy_jog_requires_live_top_unless_explicitly_isolated(self):
        window, motors, store, calls, _, _ = self.window(changer)
        stage = window.controller
        stage.connect_axis('x', 'COM41')
        with self.assertRaisesRegex(changer.HardwareError, 'UPDOWN'):
            stage.move_axis_relative('x', 100)
        stage.connect_axis('updown', 'COM42')
        motors.release_held()
        with patch.object(stage, 'check_status_bit', return_value=0) as switch:
            with self.assertRaisesRegex(changer.HardwareError, 'top'):
                stage.move_axis_relative('x', 100)
            switch.assert_called_once_with('updown', 4)
        self.assertFalse(any(call[0] == 'move' for call in calls))
        self.assertIsNone(store.pending())
        self.assertTrue(stage.move_axis_relative('x', 100).success)
        stage.shutdown()

    def test_prepare_output_verifies_newly_connected_axes_before_journaled_motion(self):
        for module in (changer, dc):
            with self.subTest(app=module.__name__):
                window, motors, store, calls, _, _ = self.window(module)
                self.startup(window)
                self.connect(window, module)
                self.wait_for(lambda: not window._safety_busy)
                self.assertTrue(motors.is_holding())
                if module is changer:
                    window._jog_axis("x", 100)
                else:
                    window._move()
                self.wait_for(lambda: window._command_thread is None)
                before_move = [call[0] for call in calls]
                move = next(call for call in calls if call[0] == "move")
                self.assertIn("verify", before_move[:before_move.index("move")])
                self.assertIn("verify", before_move[before_move.index("move") + 1:])
                self.assertEqual(move[2]["owner_app"], motors.app_id)
                self.assertEqual(move[2]["helper"], motors.app_id)
                self.assertTrue(all(axis["port"].startswith("COM") for axis in move[3]["axes"].values()))
                self.assertIsNone(store.pending())
                self.close_window(window)
                self.assertEqual(calls[-1][0], "disconnect")
                closed = store.read()
                self.assertEqual(closed["plan"]["action"], "verify_stopped")
                self.assertEqual(len(closed["record"]["cleanup_observations"]), 1 if module is changer else 4)

    def test_close_failure_retries_then_closes_anyway_with_unfinished_record(self):
        for module in (changer, dc):
            with self.subTest(app=module.__name__):
                window, _, store, calls, fail_stop, _ = self.window(module)
                self.startup(window)
                self.connect(window, module)
                self.wait_for(lambda: not window._safety_busy)
                fail_stop.set()
                with patch.object(safety_ui, "ask_close_unverified", side_effect=["retry", "close_anyway"]) as ask:
                    self.close_window(window)
                    self.assertEqual(ask.call_count, 2)
                    self.assertTrue(all("Outputs NOT verified off" in call.args[1] for call in ask.call_args_list))
                self.assertIsNotNone(store.pending())
                self.assertEqual(sum(call[0] == "stop" for call in calls), 2 if module is changer else 8)
                self.assertFalse(any(call[0] == "disconnect" for call in calls))

    def test_manual_disconnect_verifies_and_can_reopen_a_lost_port_for_stop(self):
        for module in (changer, dc):
            with self.subTest(app=module.__name__):
                window, motors, store, calls, _, _ = self.window(module)
                self.startup(window)
                self.connect(window, module)
                self.wait_for(lambda: not window._safety_busy)
                client = next(iter(motors.clients.values()))
                client.is_connected = False
                if module is changer:
                    window._disconnect_port("x")
                else:
                    window._disconnect()
                self.wait_for(lambda: not window._safety_busy)
                self.assertEqual(motors.bound, {})
                self.assertIsNone(store.pending())
                self.assertIn("open_for_stop", [call[0] for call in calls])
                self.assertEqual(len(store.read()["record"]["cleanup_observations"]), 1 if module is changer else 4)
                self.assertEqual(calls[-1][0], "disconnect")
                self.close_window(window)

    def test_cancel_close_resumes_controls_and_keeps_recovery_available(self):
        window, _, store, _, fail_stop, _ = self.window(dc)
        self.startup(window)
        self.connect(window, dc)
        self.wait_for(lambda: not window._safety_busy)
        fail_stop.set()
        with patch.object(safety_ui, "ask_close_unverified", return_value="cancel") as ask:
            window.closeEvent(QtGui.QCloseEvent())
            self.wait_for(lambda: not window._closeout.closing)
            ask.assert_called_once()
        self.assertTrue(window.connect_btn.isEnabled())
        self.assertTrue(window._safety_banner.recover_button.isEnabled())
        self.assertIsNotNone(store.pending())
        fail_stop.clear()
        window._safety_banner.recover_button.click()
        self.wait_for(lambda: not window._safety_busy)
        self.assertIsNone(store.pending())
        self.close_window(window)

    def test_spin_keeps_the_motion_record_until_verified_stop(self):
        window, _, store, calls, _, _ = self.window(dc)
        self.startup(window)
        self.connect(window, dc)
        self.wait_for(lambda: not window._safety_busy)
        window._spin()
        self.wait_for(lambda: window._command_thread is None)
        actions = [call[0] for call in calls]
        self.assertLess(actions.index("spin"), actions.index("wait_for_stop"))
        self.assertIn("verify", actions[actions.index("wait_for_stop") + 1:])
        self.assertEqual(store.read()["plan"]["action"], "spin_turning")
        self.assertTrue(store.read()["record"]["safe_state_confirmed"])
        self.close_window(window)

    def test_close_cancels_running_command_and_waits_for_verified_cleanup(self):
        for module in (changer, dc):
            with self.subTest(app=module.__name__):
                window, motors, store, calls, _, _ = self.window(module)
                self.startup(window)
                self.connect(window, module)
                self.wait_for(lambda: not window._safety_busy)
                client = next(iter(motors.clients.values()))
                client.move_entered = Event()
                if module is changer:
                    window._jog_axis("x", 100)
                else:
                    window._move()
                self.wait_for(client.move_entered.is_set)
                self.close_window(window)
                actions = [call[0] for call in calls]
                self.assertIn("verify", actions[actions.index("cancel") + 1:actions.index("disconnect")])
                self.assertIsNone(store.pending())

    def test_changed_motor_address_blocks_recovery_before_opening_ports(self):
        window, motors, store, calls, _, _ = self.window(changer)
        token = self.begin(motors, store, {"updown": "COM42"})
        motors.axes["updown"].address += 1
        self.startup(window)
        self.assertEqual(calls, [])
        self.assertEqual(store.pending()["token"], token)
        self.assertIn("original motor ports and addresses", window._safety_banner.label.text())

    def test_bundled_changer_settings_are_copied_to_a_stable_path(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bundle = root / "_MEI123"
            bundled = bundle / "settings.ini"
            bundle.mkdir()
            bundled.write_text("[MotorPrograms]\nMotorIDUpDown=19\n", encoding="utf-8")
            with (patch.object(sys, "_MEIPASS", str(bundle), create=True),
                  patch.dict("os.environ", RAPID_STATION_DATA_DIR=str(root / "station"))):
                profile = changer._load_settings_profile(bundled)
            self.assertEqual(profile.path, root / "station" / "changer_xy_control" / "settings.ini")
            self.assertEqual(profile.updown_axis.address, 19)
            self.assertEqual(profile.path.read_bytes(), bundled.read_bytes())
