from threading import Event
import unittest

from PySide6 import QtCore, QtGui, QtTest

from rapid_main.twin.model import Axis
from rapidpy_common.hardware import HardwareError
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore
from rapidpy_common.layout_store import load_layout
from xyz_fakes import GuiRig, Rig

Qt = QtCore.Qt
QTest = QtTest.QTest


class ControllerTests(Rig, unittest.TestCase):
    def test_profile_and_motor_bindings(self):
        self.assertFalse(self.connections)
        self.c.connect()
        self.assertEqual(self.connections, [(f"COM{i}", 57600) for i in range(31, 35)])
        self.assertEqual(self.c.motors.bound["turn"].address, 19)
        self.assertEqual(self.c.station.limits["z"], (-3499, 0))
        self.assertFalse(self.c.armed)
        self.c.disconnect()
        self.assertFalse(self.c.motors.bound)

    def test_duplicate_and_ambiguous_local_settings_fail_closed(self):
        import json
        from xyz_control.settings import XYZ_PATH
        original = XYZ_PATH.read_text()
        for change in ("duplicate", "ambiguous", "bad address"):
            saved = json.loads(original)
            if change == "duplicate":
                saved["ports"]["turn"] = saved["ports"]["z"]
                saved["addresses"]["turn"] = saved["addresses"]["z"]
            elif change == "ambiguous":
                saved["calibrations"]["1"] = saved["calibrations"]["46"]
            else:
                saved["addresses"]["x"] = 0
            XYZ_PATH.write_text(json.dumps(saved))
            with self.assertRaisesRegex(HardwareError, "Not configured"):
                self.create().connect()
        self.assertFalse(self.connections)

    def test_xy_requires_configured_z_even_before_reference(self):
        s = self.c.settings
        self.c.save_ports(dict(s.ports, z=""), s.addresses)
        self.c.connect()
        self.c.arm()
        for action in (lambda: self.c.home("xy", confirmed=True), lambda: self.c.jog("x", 1),
                       lambda: self.c.move(self.c.station.target(3))):
            with self.assertRaisesRegex(HardwareError, "Z is not configured"):
                action()
        with self.assertRaisesRegex(HardwareError, "not configured"):
            self.c.home("z")
        self.c.home("turn", confirmed=True)
        self.c.move({"turn": 20})
        self.assertEqual(self.moves, [(2, 20)])
        self.c.stop()
        self.assertCountEqual(self.halts, [1, 2, 4])
        self.c.disconnect()

    def test_disarmed_unhomed_and_stale(self):
        self.c.connect()
        with self.assertRaisesRegex(HardwareError, "armed"):
            self.c.home("z")
        self.c.arm()
        with self.assertRaisesRegex(HardwareError, "not homed"):
            self.c.move({"turn": 100})
        with self.assertRaisesRegex(HardwareError, "Confirm"):
            self.c.home("turn")
        self.now += 3
        self.assertEqual(self.c.state, "Stale reading")
        with self.assertRaisesRegex(HardwareError, "Stale"):
            self.c.home("z")
        self.assertFalse(self.moves)

    def test_lease_held_elsewhere(self):
        self.c.connect()
        self.c.arm()
        self.stops.clear()
        other = HardwareSafetyStore(self.store.path)
        with other.operation_lease(), self.assertRaises(HardwareSafetyError):
            self.c.home("z")
        self.assertFalse(self.stops)
        self.assertFalse(self.c.armed)
        self.assertFalse(self.moves)

    def test_foreign_journal_blocks_arming(self):
        self.c.connect()
        other = HardwareSafetyStore(self.store.path)
        other.begin("motion_diagnostic", {"owner_app": "rapid_main"}, {})
        self.assertEqual(self.c.pending().kind, "foreign")
        with self.assertRaisesRegex(HardwareSafetyError, "RAPID"):
            self.c.arm()
        self.assertIsNone(self.c.pending().state["record"])
        self.assertFalse(self.moves)

    def test_xy_requires_both_top_switch_and_near_zero_even_for_home(self):
        self.ready()
        for self.top, self.raw[3] in ((False, 0), (True, -300)):
            self.c.poll()
            for action in (lambda: self.c.jog("y", 10), lambda: self.c.home("xy", confirmed=True)):
                with self.assertRaisesRegex(HardwareError, "clearance"):
                    action()
        self.assertFalse(self.moves)

    def test_clearance_lost_between_preview_and_journal_admission(self):
        self.ready()
        self.top = False
        with self.assertRaisesRegex(HardwareError, "clearance"):
            self.c.move({"x": 10})
        self.assertFalse(self.moves)
        self.assertFalse(self.c.armed)
        self.assertEqual(self.c.state, "Faulted")
        self.assertIsNone(self.store.pending())

    def test_descent_checks_alignment_and_all_targets_check_limits(self):
        self.ready()
        self.raw[1] = 400
        self.c.poll()
        with self.assertRaisesRegex(HardwareError, "hole"):
            self.c.jog("z", -2000)
        for axis, value in (("x", 99999), ("y", -99999), ("z", -3500), ("turn", 8001)):
            with self.assertRaisesRegex(HardwareError, "soft limits"):
                self.c.move({axis: value})
        self.assertFalse(self.moves)
        self.c.move(self.c.station.target(46))
        self.c.move({"z": -3000})
        self.assertEqual(self.moves[-1], (3, -3000))
        self.assertIsNone(self.store.pending())
        self.assertTrue(self.store.read()["record"]["safe_state_confirmed"])

    def test_stop_always_attempts_every_controller(self):
        self.c.connect()
        self.failed_port = "COM31"
        with self.store.operation_lease(), self.assertRaisesRegex(HardwareSafetyError, "Halt unverified"):
            self.c.stop()
        self.assertCountEqual(self.halts, [1, 2, 3, 4])
        self.assertFalse(self.c.armed)

    def test_jog_refuses_drift_before_dispatch(self):
        self.ready()
        self.raw[2] = 400
        with self.assertRaisesRegex(HardwareError, "changed before jog"):
            self.c.jog("turn", 10)
        self.assertFalse(self.moves)

    def test_changed_alignment_under_lease_blocks_descent(self):
        self.ready()
        self.raw[1] = 200
        with self.assertRaisesRegex(HardwareError, "calibrated hole"):
            self.c.move({"z": -1000})
        self.assertFalse(self.moves)

    def test_invalid_velocity_invalidates_reference(self):
        self.ready()
        self.velocity = 1
        with self.assertRaises(HardwareError):
            self.c.poll()
        self.assertFalse(self.c.homed)
        self.assertFalse(self.c.armed)


class TwinTests(GuiRig, unittest.TestCase):
    def test_unconfigured_window(self):
        s = self.c.settings
        self.c.save_ports(dict.fromkeys(s.ports, ""), s.addresses)
        w = self.window()
        self.assertIn("Ports", w.warning.label.text())
        self.assertTrue(w.ports_button.isEnabled())
        self.assertFalse(w.connection.isEnabled())
        self.assertFalse(w.commands.isEnabled())
        self.assertFalse(self.connections)

    def test_drag_snap_nudge_cancel_and_enter(self):
        self.ready()
        w = self.window()
        side = w.cutaway
        for target in (-2000, 0, -3000):
            QTest.mousePress(side, Qt.LeftButton, pos=side.point(0).toPoint())
            p = side.point(target).toPoint() + QtCore.QPoint(0, 2)
            QTest.mouseMove(side, p)
            QTest.mouseRelease(side, Qt.LeftButton, pos=p)
            self.assertEqual(w.ghost, {"z": target})
        QTest.keyClick(side, Qt.Key_Up)
        self.assertEqual(w.ghost, {"z": -2999})
        wheel = QtGui.QWheelEvent(p, p, QtCore.QPoint(), QtCore.QPoint(0, -120),
                                  Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(side, wheel)
        self.assertEqual(w.ghost, {"z": -3000})
        QTest.keyClick(side, Qt.Key_Escape)
        self.assertFalse(w.ghost)
        QTest.mouseClick(side, Qt.LeftButton, pos=p)
        self.assertFalse(self.moves)
        QTest.keyClick(side, Qt.Key_Return)
        self.wait(lambda: not w._busy())
        self.assertEqual(self.moves, [(3, -3000)])

    def test_live_readback_and_auto_track(self):
        self.ready()
        w = self.window()
        w.workspace.toggle("twins")
        self.raw[3], self.top = -1000, False
        w._poll()
        self.wait(lambda: not w._busy())
        self.assertFalse(w.workspace.collapsed["twins"])
        self.assertEqual(w.cutaway.actual, -1000)
        lift = next(view for view in w.presenter.view.axes if view.axis == Axis.LIFT)
        self.assertEqual(lift.position, -10.)
        w.track.setChecked(False)
        w.workspace.toggle("twins")
        self.raw[3] = -1100
        w._poll()
        self.wait(lambda: not w._busy())
        self.assertTrue(w.workspace.collapsed["twins"])
        self.assertEqual(w.rows["z"][0].text(), "-1100")

    def test_unverified_close_keeps_stop_and_recovery_available(self):
        self.c.connect()
        w = self.window()
        self.velocity = 1
        try:
            w.close()
            self.wait(lambda: not w._busy())
            self.assertTrue(w.isVisible())
            self.assertTrue(w.stop_button.isEnabled())
            self.assertTrue(self.c.motors.bound)
            self.assertEqual(self.c.pending().kind, "own")
            self.assertTrue(w.safety.recover_button.isVisible())
        finally:
            self.velocity = 0
        w.safety.recover_button.click()
        self.wait(lambda: not w._busy())
        self.assertIsNone(self.store.pending())

    def test_close_during_move_cancels_before_next_leg_and_verifies_all(self):
        self.ready()
        w = self.window()
        self.block = Event()
        w._move({"x": 500, "y": 600})
        self.wait(self.block.is_set)
        w.refresh()
        self.assertEqual(w.rows["x"][0].text(), "250")
        self.assertTrue(w.stop_button.isEnabled())
        self.assertEqual(self.c.state, "Moving")
        with self.assertRaises(HardwareError):
            self.c.poll()
        with self.assertRaises(HardwareSafetyError), self.store.operation_lease():
            self.fail("motion must own the lease")
        w.close()
        self.wait(lambda: not w.isVisible())
        self.assertCountEqual(self.halts, [1, 2, 3, 4])
        self.assertEqual(self.moves, [(1, 500)])
        self.assertFalse(self.c.motors.bound)
        with self.store.operation_lease():
            self.assertIsNone(self.store.pending())
        self.assertIsNotNone(load_layout(w.layout_path, card_keys=w.workspace.specs))

