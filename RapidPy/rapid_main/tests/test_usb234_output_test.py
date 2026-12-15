"""The bench dialog must leave physical outputs alone until the operator acts."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from rapid_main.app import MainWindow
from rapidpy_common.hardware_safety import HardwareSafetyStore
from rapidpy_common.mcc_daq import MccError
from usb234_output_test.app import (
    AUXPORT, BIP10VOLTS, Usb234OutputTestDialog, _bench_dialog_lock, _registered_device,
    show_output_test,
)


class Usb234OutputTestDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.daq = Mock()
        self.daq.analog_output.return_value = 32768
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = HardwareSafetyStore(Path(directory.name) / "safety.json")
        self.dialog = Usb234OutputTestDialog("28BCBAA", self.daq, store=store)
        self.addCleanup(self._finish_close)

    def wait_until(self, predicate):
        deadline = monotonic() + 10
        while monotonic() < deadline:
            QtCore.QCoreApplication.processEvents()
            if predicate():
                return
            sleep(0.01)
        self.fail("Timed out waiting for the bench fake.")

    def _wait_for_io(self):
        self.wait_until(lambda: not self.dialog._work_active)

    def _finish_close(self):
        self._wait_for_io()
        with patch("rapidpy_common.safety_ui.ask_close_unverified", return_value="close_anyway"):
            self.dialog.close()
            self.wait_until(lambda: self.dialog._closeout._confirmed)
        self.dialog.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)

    @staticmethod
    def _off_call(bit):
        # VB6 rest levels: ARM disconnected, IRM not firing, everything else low.
        if bit in (4, 7):
            return call.release_digital_output(AUXPORT, bit)
        return call.digital_output(AUXPORT, bit, bit in (0, 1))

    def _all_off_calls(self):
        return [
            call.analog_output(0, 0.0, BIP10VOLTS),
            call.analog_output(1, 0.0, BIP10VOLTS),
            *(self._off_call(bit) for bit in range(8)),
        ]

    def _arm_bench(self):
        self.dialog._armed.setChecked(True)
        self._wait_for_io()
        self.assertEqual(self.daq.mock_calls, self._all_off_calls())
        self.daq.reset_mock()

    def test_guide_and_icon_are_available_without_arming(self):
        self.assertFalse(self.dialog.windowIcon().isNull())
        guide = next(button for button in self.dialog.findChildren(QtWidgets.QPushButton)
                     if button.text() == "Test Guide")
        guide_text = []

        def capture(dialog):
            guide_text.append(dialog.findChild(QtWidgets.QTextBrowser).toPlainText())

        with patch.object(QtWidgets.QDialog, "exec", new=capture):
            guide.click()
        self.assertIn("DIO0–DIO7", guide_text[0])
        self.assertIn("Rod vacuum valve (VacuumToggleA)", guide_text[0])
        self.assertIn("AOUT0 (pin 14, ARMVoltageOut)", guide_text[0])
        self.assertIn("DIO0 (pin 17, ARMSet)", guide_text[0])
        self.assertIn("ADwin generated the alternating", " ".join(guide_text[0].split()))
        self.assertEqual(self.daq.mock_calls, [])

    def test_opening_and_closing_disarmed_make_no_driver_calls(self):
        _, high = self.dialog._command_buttons[("digital", 2)]
        self.assertFalse(high.isEnabled())
        high.click()
        self.dialog.reject()
        self.wait_until(lambda: self.dialog._closeout._confirmed)
        self.assertEqual(self.daq.mock_calls, [])

    def test_can_switch_each_digital_line_low_high_and_off(self):
        self._arm_bench()
        self.assertEqual(len(self.dialog._command_buttons), 10)
        for bit in range(8):
            with self.subTest(bit=bit):
                output = ("digital", bit)
                low, high = self.dialog._command_buttons[output]
                off = self.dialog._off_buttons[output]
                adjacent = self.dialog._command_buttons[("digital", (bit + 1) % 8)][0]
                low.click()
                self._wait_for_io()
                self.assertTrue(high.isEnabled())
                self.assertTrue(adjacent.isEnabled())
                high.click()
                self._wait_for_io()
                self.assertEqual(self.daq.mock_calls, [
                    call.digital_output(AUXPORT, bit, False),
                    call.digital_output(AUXPORT, bit, True),
                ])
                self.assertTrue(off.isEnabled())
                self.daq.reset_mock()
                off.click()
                self._wait_for_io()
                self.assertEqual(self.daq.mock_calls, [self._off_call(bit)])
                self.assertTrue(adjacent.isEnabled())
                self.daq.reset_mock()

    def test_reset_all_during_a_hold_switches_every_output_off(self):
        self._arm_bench()
        self.dialog._command_buttons[("digital", 6)][1].click()
        self._wait_for_io()
        self.dialog._reset_button.click()
        self._wait_for_io()
        self.assertEqual(self.daq.mock_calls, [
            call.digital_output(AUXPORT, 6, True), self._off_call(6), *self._all_off_calls()])
        self.assertFalse(self.dialog._session.is_holding())
        self.assertIsNone(self.dialog._session.store.pending())

    def test_failed_level_change_returns_the_line_to_its_off_level(self):
        self._arm_bench()
        low, high = self.dialog._command_buttons[("digital", 6)]
        high.click()
        self._wait_for_io()
        self.daq.reset_mock()
        self.daq.digital_output.side_effect = [RuntimeError("write failed"), None]
        low.click()
        self._wait_for_io()
        self.assertIn("write failed", self.dialog._status.text())
        self.assertEqual(self.daq.mock_calls, [call.digital_output(AUXPORT, 6, False), self._off_call(6)])
        self.assertFalse(self.dialog._session.is_holding())

    def test_custom_aout0_range_blocks_invalid_values_and_off_zeroes_output(self):
        self._arm_bench()
        for text in ("", "-0.001", "1.001", "0.7345", "invalid"):
            with self.subTest(text=text):
                self.dialog._aout0_voltage.setText(text)
                self.assertFalse(self.dialog._aout0_apply.isEnabled())
                self.dialog._apply_aout0()
                self.assertEqual(self.daq.mock_calls, [])
        for text in ("0.000", "0.734", "1.000"):
            with self.subTest(text=text):
                self.dialog._aout0_voltage.setText(text)
                self.assertTrue(self.dialog._aout0_apply.isEnabled())
                self.dialog._aout0_apply.click()
                self._wait_for_io()
                self.dialog._off_buttons[("analog", 0)].click()
                self._wait_for_io()
                self.assertEqual(self.daq.mock_calls, [
                    call.analog_output(0, float(text), BIP10VOLTS),
                    call.analog_output(0, 0.0, BIP10VOLTS),
                ])
                self.daq.reset_mock()

    def test_close_switches_off_the_output_in_use(self):
        self._arm_bench()
        _, one_volt = self.dialog._command_buttons[("analog", 1)]
        one_volt.click()
        self._wait_for_io()
        self.dialog.reject()
        self.wait_until(lambda: self.dialog._closeout._confirmed)
        self.assertEqual(self.daq.mock_calls, [call.analog_output(1, 1.0, BIP10VOLTS), call.analog_output(1, 0.0, BIP10VOLTS)])

    def test_startup_reset_attempts_all_lines_and_blocks_test_on_error(self):
        self.daq.analog_output.side_effect = [RuntimeError("AOUT0 offline"), 32768]
        self._arm_bench()
        self.assertIn("AOUT0", self.dialog._status.text())
        self.assertFalse(self.dialog._command_buttons[("digital", 2)][1].isEnabled())
        self.daq.analog_output.side_effect = None
        self.dialog._reset_button.click()
        self._wait_for_io()
        self.assertEqual(self.daq.mock_calls, self._all_off_calls())
        self.assertTrue(self.dialog._command_buttons[("digital", 2)][1].isEnabled())

    def test_failed_reset_blocks_further_commands_until_cleanup(self):
        self._arm_bench()
        self.daq.digital_output.side_effect = RuntimeError("board offline")
        self.dialog.show()
        self.wait_until(lambda: self.dialog._startup_done)
        _, high = self.dialog._command_buttons[("digital", 2)]
        high.click()
        self._wait_for_io()
        self.assertIn("Off commands failed on DIO2", self.dialog._status.text())
        self.assertFalse(high.isEnabled())
        self.assertTrue(self.dialog._reset_button.isEnabled())
        with patch("rapidpy_common.safety_ui.ask_close_unverified", return_value="cancel") as ask:
            self.dialog.close()
            self.wait_until(lambda: ask.called and not self.dialog._closing_requested)
        self.assertTrue(self.dialog.isVisible())
        self.daq.digital_output.side_effect = None
        self.dialog._reset_button.click()
        self._wait_for_io()
        self.assertTrue(high.isEnabled())
        self.dialog.reject()

    def _run_bench(self, operate):
        """Run the real bench entry point against a simulated MCC library."""
        serial = uuid4().hex.upper()
        ul = Mock(ULError=RuntimeError)
        ul.get_board_number.return_value = -1
        ul.get_daq_device_inventory.side_effect = AssertionError("The test must not look for hardware.")
        daq = Mock(board=99)
        daq.analog_output.return_value = 32768
        with TemporaryDirectory() as directory:
            def drive(dialog, **_):
                with patch.object(self, "dialog", dialog):
                    self.wait_until(lambda: dialog._startup_done)
                    dialog._armed.setChecked(True)
                    self._wait_for_io()
                    operate(dialog, ul, daq)
                    self._finish_close()

            with (
                patch("usb234_output_test.app.default_safety_path", return_value=Path(directory) / "safety.json"),
                patch("usb234_output_test.app._mcc_devices", return_value=(ul, 1026, [SimpleNamespace(unique_id=serial)])),
                patch("usb234_output_test.app.MccDaq", return_value=daq),
                patch("rapidpy_common.safety_ui.exec_with_closeout", side_effect=drive),
            ):
                show_output_test(serial=serial)
        return ul

    def test_board_is_registered_once_for_the_whole_test(self):
        # Registering again between commands can pulse the lines, which VB6 never did.
        def operate(dialog, ul, daq):
            daq.reset_mock()
            for step in (
                lambda: dialog._apply("digital", 2, False),
                lambda: dialog._apply("digital", 2, True),
                lambda: dialog._switch_off("digital", 2),
                lambda: dialog._apply("digital", 6, True),
                dialog._reset_all,
            ):
                step()
                self._wait_for_io()
            self.assertEqual(daq.mock_calls[:3], [
                call.digital_output(AUXPORT, 2, level) for level in (False, True, False)
            ])
            self.assertEqual(ul.create_daq_device.call_count, 1)
            ul.release_daq_device.assert_not_called()

        ul = self._run_bench(operate)
        self.assertEqual(ul.create_daq_device.call_count, 1)
        ul.release_daq_device.assert_called_once_with(99)

    def test_board_is_registered_again_after_a_failed_command(self):
        def operate(dialog, ul, daq):
            daq.digital_output.side_effect = MccError("unplugged")
            dialog._apply("digital", 2, True)
            self._wait_for_io()
            self.assertIn("unplugged", dialog._status.text())
            ul.release_daq_device.assert_called_once_with(99)
            daq.digital_output.side_effect = None
            dialog._recover()
            self._wait_for_io()
            self.assertEqual(ul.create_daq_device.call_count, 2)
            self.assertFalse(dialog._session.is_holding())

        self._run_bench(operate)


class Usb234LaunchTests(unittest.TestCase):
    def test_built_in_test_reserves_station_resources_until_dialog_closes(self):
        window = Mock(
            config=SimpleNamespace(general=SimpleNamespace(nocomm=False)),
        )
        window._has_active_automation.return_value = False
        lease = window.acquire_devices.return_value
        with patch("usb234_output_test.app.show_output_test") as show:
            show.side_effect = lambda parent: lease.release.assert_not_called()
            MainWindow._launch_usb234_test(window)

        window.acquire_devices.assert_called_once_with(
            ("measurement", "vacuum", "af_demag", "irm"),
            "usb234_output_test",
            allow_reentrant=False,
        )
        show.assert_called_once_with(window)
        lease.release.assert_called_once_with()

    def test_built_in_test_cannot_open_during_automation_or_simulation(self):
        for nocomm, active in ((True, False), (False, True)):
            with self.subTest(nocomm=nocomm, active=active):
                window = Mock(config=SimpleNamespace(general=SimpleNamespace(nocomm=nocomm)))
                window._has_active_automation.return_value = active
                with patch("usb234_output_test.app.show_output_test") as show:
                    MainWindow._launch_usb234_test(window)
                show.assert_not_called()
                window.acquire_devices.assert_not_called()

    def test_lock_excludes_another_test_and_is_released_on_close(self):
        serial = uuid4().hex
        with _bench_dialog_lock(serial):
            with self.assertRaisesRegex(MccError, "Close the other RAPID bench test"):
                with _bench_dialog_lock(serial):
                    self.fail("A second dialog reserved the same board")
        with _bench_dialog_lock(serial):
            pass

    def test_existing_instacal_registration_is_preserved(self):
        ul = Mock()
        ul.get_board_number.return_value = 4
        with patch("usb234_output_test.app.MccDaq") as mcc:
            with _registered_device(ul, object(), 1026) as daq:
                self.assertIs(daq, mcc.return_value)
        mcc.assert_called_once_with(4)
        ul.create_daq_device.assert_not_called()
        ul.release_daq_device.assert_not_called()

    def test_temporary_registration_skips_occupied_number_and_is_released(self):
        class UlError(RuntimeError):
            errorcode = 1026

        ul = Mock(ULError=UlError)
        ul.get_board_number.return_value = -1
        ul.create_daq_device.side_effect = [UlError(), None]
        device = object()
        with patch("usb234_output_test.app.MccDaq") as mcc:
            with _registered_device(ul, device, 1026):
                ul.release_daq_device.assert_not_called()
        self.assertEqual(ul.create_daq_device.call_args_list, [call(99, device), call(98, device)])
        mcc.assert_called_once_with(98)
        ul.release_daq_device.assert_called_once_with(98)
