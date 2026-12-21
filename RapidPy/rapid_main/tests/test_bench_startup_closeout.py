"""Bench startup and closeout checks using fake devices and an isolated safety file."""

from contextlib import contextmanager
from pathlib import Path
import gc
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread, get_ident
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from PySide6 import QtCore, QtGui, QtMultimedia, QtWidgets

from com_port_mapper.com_port_mapper.app import MainWindow as MapperWindow
from com_port_mapper.com_port_mapper.probe import ProbeReleaseError
from manual_measurement_harness.manual_measurement_harness.app import MainWindow as HarnessWindow
from rapidpy_common.gaussmeter import GaussmeterConnectionError, _Gm0GaussmeterBackend
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore
from rapidpy_common.safety_ui import SafetyBanner
from susceptibility_meter.app import MeterWindow
from susceptibility_meter.port_probe import DiagnosticReleaseError, probe_ms2
from usb234_output_test.app import AUXPORT, BIP10VOLTS, Usb234OutputTestDialog
from vrm_logger.app import MainWindow as VrmWindow
from vrm_logger.squid_serial import SquidReadCancelled, SquidSerialClient
from vrm_logger.config import AppConfig, stable_calibration_path
from webcam_viewer.app import WebcamWidget
from tests.af_fakes import other_process


def wait_until(predicate):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        QtCore.QCoreApplication.processEvents()
        if predicate():
            return
        sleep(0.01)
    raise AssertionError("Timed out waiting for the window to finish.")


def delete_window(window):
    window.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    gc.collect()


class FakeMapperWindow(MapperWindow):
    def _build_ui(self):
        self._safety_banner = SafetyBanner(self)
        self.status_label = QtWidgets.QLabel(self)
        self.usb234_status_label = QtWidgets.QLabel(self)
        self._header = SimpleNamespace(status_chip=QtWidgets.QLabel(self))
        self.console = QtWidgets.QPlainTextEdit(self)
        self.table = Mock()
        self.details = Mock()
        self.enhanced_only = QtWidgets.QCheckBox(self)
        self.sweep_btn = Mock()
        self.ms2_btn = Mock()
        self.stop_btn = Mock()

    def _apply_module_style_overrides(self):
        pass

    def _wire_events(self):
        pass

    def _update_probe_capabilities(self):
        pass

    def _refresh_summary_metrics(self):
        pass

    def _update_details(self):
        pass


class Usb234LifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = HardwareSafetyStore(Path(self.folder.name) / "safety.json")
        self.daq = Mock()
        self.daq.analog_output.return_value = 32768
        self.opened = []

        @contextmanager
        def open_board(serial):
            self.opened.append((serial, get_ident()))
            yield self.daq

        self.dialog = Usb234OutputTestDialog("SELECTED", None, store=self.store, open_board=open_board)
        self.addCleanup(self._close_dialog)

    def _close_dialog(self):
        if self.dialog.isVisible():
            with patch("rapidpy_common.safety_ui.ask_close_unverified", return_value="close_anyway"):
                self.dialog.close()
                wait_until(lambda: not self.dialog.isVisible())
        delete_window(self.dialog)

    def _show(self):
        self.dialog.show()
        wait_until(lambda: self.dialog._startup_done)

    def _seed_own_record(self):
        return self.store.begin("station_diagnostic", {
            "action": "hold_output", "helper": "usb234_output_test", "owner_app": "usb234_output_test",
            "board_serial": "ORIGINAL", "channel": ["digital", 3],
        }, {"board_serial": "ORIGINAL", "channel_map": self.dialog._session.channel_map})

    def _arm(self):
        self._show()
        self.dialog._armed.setChecked(True)
        wait_until(lambda: not self.dialog._work_active)
        self.daq.reset_mock()

    def _activate(self, channel):
        self.dialog._command_buttons["digital", channel][1].click()
        wait_until(lambda: not self.dialog._work_active)

    def test_startup_recovers_original_board_once_without_arming(self):
        original_token = self._seed_own_record()
        self._show()
        self.assertEqual([serial for serial, _ in self.opened], ["ORIGINAL"])
        self.assertNotEqual(self.opened[0][1], get_ident())
        self.assertFalse(self.dialog._armed.isChecked())
        self.assertIsNone(self.store.pending())
        verified = self.store.read()
        self.assertEqual(verified["token"], original_token)
        self.assertEqual(len(verified["record"]["acknowledged_off"]), 10)
        self.assertIs(verified["record"]["physical_readback"], False)
        self.assertIn("No physical readback", self.dialog._status.text())
        self.assertEqual(self.daq.analog_output.call_args_list, [
            call(0, 0.0, BIP10VOLTS), call(1, 0.0, BIP10VOLTS),
        ])
        self.assertEqual(self.daq.digital_output.call_args_list, [
            call(AUXPORT, bit, level)
            for bit, level in ((0, True), (1, True), (2, False), (3, False), (5, False), (6, False))
        ])
        self.assertEqual(self.daq.release_digital_output.call_args_list, [call(AUXPORT, 4), call(AUXPORT, 7)])

    def test_live_owner_keeps_usb_output_controls_disarmed(self):
        with other_process("adwin_comms") as (owner, _):
            self.store.begin("af_diagnostic", {"action": "manual_output"}, {})
            self._show()
            self.assertIn(f"(PID {owner['pid']})", self.dialog._banner.label.text())
            self.assertFalse(self.dialog._armed.isEnabled())
            self.assertFalse(self.dialog._reset_button.isEnabled())
            self.assertEqual(self.opened, [])
            self.assertEqual(self.daq.mock_calls, [])

    def test_foreign_record_banner_skips_hardware_even_when_arming(self):
        token = self.store.begin("af", {}, {})
        self._show()
        self.assertTrue(self.dialog._banner.isVisible())
        self.assertIn("RAPID", self.dialog._banner.label.text())
        self.assertIn("Treatment Recovery", self.dialog._banner.label.text())
        self.assertFalse(self.dialog._banner.recover_button.isVisible())
        self.dialog._armed.setChecked(True)
        wait_until(lambda: not self.dialog._work_active)
        self.dialog.reject()
        wait_until(lambda: not self.dialog.isVisible())
        self.assertEqual(self.store.pending()["token"], token)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.daq.mock_calls, [])

    def test_switching_channels_releases_previous_hold_before_new_write(self):
        self._arm()
        self._activate(1)
        first = self.store.pending()
        self.assertEqual(first["plan"]["owner_app"], "usb234_output_test")
        self.assertEqual(first["family"], "station_diagnostic")
        with self.assertRaises(HardwareSafetyError):
            with self.store.operation_lease():
                self.fail("Station operation was not reserved while driving an output.")
        self._activate(2)
        self.assertIsNone(self.store.pending())
        self.assertEqual(self.store.valves.pending()["plan"]["channel"], ["digital", 2])
        self.assertEqual(self.daq.mock_calls, [
            call.digital_output(AUXPORT, 1, True),
            call.digital_output(AUXPORT, 1, True),  # off: VB6 rests IRM fire high
            call.digital_output(AUXPORT, 2, True),
        ])

    def test_close_does_not_open_a_different_pending_board(self):
        self._show()
        token = self._seed_own_record()
        with patch("rapidpy_common.safety_ui.ask_close_unverified", return_value="close_anyway") as ask:
            self.dialog.close()
            wait_until(lambda: not self.dialog.isVisible())
        ask.assert_called_once()
        self.assertEqual(self.opened, [])
        self.assertEqual(self.store.pending()["token"], token)

    def test_close_drives_the_held_vacuum_valve_low_and_leaves_it_driven(self):
        self._arm()
        self._activate(6)
        self.dialog.reject()
        wait_until(lambda: not self.dialog.isVisible())
        self.assertIsNone(self.store.valves.pending())
        self.assertEqual(self.daq.mock_calls, [
            call.digital_output(AUXPORT, 6, True), call.digital_output(AUXPORT, 6, False)])

    @contextmanager
    def _xyz_move(self):
        """A live XYZ Control motor command, as its controller journals it."""
        xyz = HardwareSafetyStore(self.store.path, shares_valves=True)
        with xyz.operation_lease():
            token = xyz.begin("motion_diagnostic", {
                "action": "move", "helper": "xyz_control", "owner_app": "xyz_control"}, {})
            try:
                yield
            finally:
                self.assertEqual(self.store.pending()["token"], token)
                xyz.finish(token, {}, SimpleNamespace(
                    safe_state_confirmed=True, simulated=False,
                    to_dict=lambda: {"safe_state_confirmed": True, "simulated": False}))

    def test_valves_switch_while_xyz_moves_and_other_outputs_wait(self):
        self._arm()
        with self._xyz_move():
            wait_until(lambda: not self.dialog._motion.isHidden())
            self._activate(6)
            self.dialog._command_buttons["digital", 6][0].click()
            wait_until(lambda: not self.dialog._work_active)
            self.assertEqual(self.daq.mock_calls, [
                call.digital_output(AUXPORT, 6, True), call.digital_output(AUXPORT, 6, False)])
            self.daq.reset_mock()
            self._activate(1)
            self.assertIn("XYZ Control is moving", self.dialog._status.text())
            self.assertEqual(self.daq.mock_calls, [])  # the held vacuum is left alone
            self.assertEqual(self.dialog._session.active, ("digital", 6))
            self.assertTrue(self.dialog._command_buttons["digital", 6][1].isEnabled())
            self.assertTrue(self.dialog._off_buttons["digital", 6].isEnabled())
            self.daq.reset_mock()
            self._activate(2)
            self.dialog._reset_button.click()
            wait_until(lambda: not self.dialog._work_active)
            self.assertIn("other outputs were not reset", self.dialog._status.text())
            self.assertEqual({entry.args[1] for entry in self.daq.mock_calls}, {2, 6})
            self.assertFalse(self.dialog._session.is_holding())
        wait_until(self.dialog._motion.isHidden)
        self.daq.reset_mock()
        self._activate(1)
        self.daq.digital_output.assert_called_once_with(AUXPORT, 1, True)

    def test_xyz_moves_beside_a_held_valve_but_not_beside_another_output(self):
        self._arm()
        self._activate(6)
        with self._xyz_move():
            self.assertTrue(self.dialog._session.is_holding())
        with self.assertRaisesRegex(HardwareSafetyError, "USB-234 Output Test"), self.store.operation_lease():
            self.fail("Another app used the instrument while the valve was on.")
        self._activate(5)
        with self.assertRaises(HardwareSafetyError), self._xyz_move():
            self.fail("XYZ moved while the pump output was held.")

    def test_arming_waits_for_xyz_to_stop(self):
        self._show()
        with self._xyz_move():
            self.dialog._armed.setChecked(True)
            wait_until(lambda: not self.dialog._work_active)
            self.assertIn("XYZ Control is moving", self.dialog._status.text())
            self.assertFalse(self.dialog._output_ready)
        self.assertEqual(self.daq.mock_calls, [])
        self.dialog._reset_button.click()
        wait_until(lambda: not self.dialog._work_active)
        self.assertTrue(self.dialog._output_ready)

    def test_interrupted_valve_test_recovers_only_the_valves(self):
        self.store.valves.begin("station_diagnostic", {
            "action": "hold_output", "helper": "usb234_output_test", "owner_app": "usb234_output_test",
            "board_serial": "ORIGINAL", "channel": ["digital", 6],
        }, {"board_serial": "ORIGINAL", "channel_map": self.dialog._session.channel_map})
        self._show()
        self.assertIsNone(self.store.valves.pending())
        self.assertEqual(self.daq.mock_calls, [
            call.digital_output(AUXPORT, 2, False), call.digital_output(AUXPORT, 6, False)])

    def test_close_retry_then_close_anyway_leaves_operation_pending(self):
        self._arm()
        self._activate(6)
        before = self.store.valves.pending()
        self.assertIsNotNone(before)
        self.daq.reset_mock()
        for command in (self.daq.analog_output, self.daq.digital_output, self.daq.release_digital_output):
            command.side_effect = OSError("Board unplugged")
        with patch("rapidpy_common.safety_ui.ask_close_unverified",
                   side_effect=["retry", "close_anyway"]) as ask:
            self.dialog.close()
            wait_until(lambda: not self.dialog.isVisible())
        self.assertEqual(ask.call_count, 2)
        self.assertIn("No physical readback", ask.call_args.args[1])
        self.assertEqual(self.store.valves.pending(), before)
        # The held valve first, then both valves on the retry.
        self.assertEqual(len(self.daq.mock_calls), 1 + 2)

    def test_startup_failure_keeps_record_and_waits_for_explicit_recovery(self):
        token = self._seed_own_record()
        self.daq.release_digital_output.side_effect = OSError("Board unavailable")
        self._show()
        self.assertEqual(self.store.pending()["token"], token)
        self.assertTrue(self.dialog._banner.recover_button.isVisible())
        self.dialog._startup()
        wait_until(lambda: not self.dialog._work_active)
        self.assertEqual(len(self.opened), 1)
        self.daq.release_digital_output.side_effect = None
        self.dialog._banner.recover_button.click()
        wait_until(lambda: not self.dialog._work_active)
        self.assertIsNone(self.store.pending())
        self.assertEqual(len(self.opened), 2)


class BenchDeviceCloseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_mapper_skips_active_probe_when_rapid_has_pending_operation(self):
        with TemporaryDirectory() as folder:
            store = HardwareSafetyStore(Path(folder) / "safety.json")
            store.begin("rrm", {}, {})
            with patch("com_port_mapper.com_port_mapper.app.HardwareSafetyStore", return_value=store):
                window = FakeMapperWindow()
            self.addCleanup(delete_window, window)
            try:
                with patch.object(window, "_start_worker") as start:
                    window.start_sweep()
                    start.assert_not_called()
                self.assertIn("RAPID", window._safety_banner.label.text())
                self.assertTrue(window._safety_banner.recover_button.isHidden())
            finally:
                window.close()

    def test_mapper_waits_for_sweep_then_retries_failed_port_release(self):
        with TemporaryDirectory() as folder:
            store = HardwareSafetyStore(Path(folder) / "safety.json")
            retry = Mock()
            entered, stopped = Event(), Event()

            def sweep(*, stop_requested, **kwargs):
                entered.set()
                while not stop_requested():
                    stopped.wait(0.01)
                stopped.set()
                raise ProbeReleaseError("COM12", retry)

            with (patch("com_port_mapper.com_port_mapper.app.HardwareSafetyStore", return_value=store),
                  patch("com_port_mapper.com_port_mapper.app.sweep_ports", side_effect=sweep),
                  patch("com_port_mapper.com_port_mapper.app.list_usb234", return_value=[]),
                  patch("com_port_mapper.com_port_mapper.app.ask_close_unverified", return_value="retry") as ask):
                window = FakeMapperWindow()
                self.addCleanup(delete_window, window)
                window._startup_sweep.stop()
                window.show()
                window.start_sweep()
                try:
                    self.assertTrue(entered.wait(2))
                finally:
                    self.assertFalse(window.close())
                    wait_until(lambda: not window.isVisible())
                self.assertTrue(stopped.is_set())
                retry.assert_called_once()
                ask.assert_called_once()

    def test_susceptibility_close_can_retry_then_close_anyway(self):
        window = MeterWindow(enumerate_ports=lambda: [])
        self.addCleanup(delete_window, window)
        client = window._client = Mock(is_connected=True)
        client.close.side_effect = OSError("Original port still open")
        window.show()
        with patch("susceptibility_meter.app.ask_close_unverified",
                   side_effect=["retry", "close_anyway"]) as ask:
            self.assertFalse(window.close())
            wait_until(lambda: not window.isVisible())
        self.assertEqual(client.close.call_count, 2)
        self.assertIn("Could not close the serial port", ask.call_args.args[1])

    def test_ms2_probe_cancels_without_trying_another_framing_and_retains_failed_close(self):
        requested = Event()
        line = Mock(port="COM12", is_open=True)
        line.write.return_value = 2
        line.read.side_effect = lambda _: (requested.set(), b"")[1]
        line.close.side_effect = OSError("Original port still open")
        with patch("susceptibility_meter.port_probe.prepare_ms2_serial", return_value=line):
            with self.assertRaises(DiagnosticReleaseError) as release:
                probe_ms2("COM12", stop_requested=requested.is_set)
        line.write.assert_called_once_with(b"M\r")
        line.read.assert_called_once_with(1)
        self.assertIs(release.exception.transport, line)
        line.close.side_effect = lambda: setattr(line, "is_open", False)
        release.exception.retry()
        self.assertFalse(line.is_open)

    def test_simulated_harness_waits_for_worker_to_finish(self):
        window = HarnessWindow()
        self.addCleanup(delete_window, window)
        worker = window._worker = Mock()
        worker.isRunning.return_value = True
        window.show()
        self.assertFalse(window.close())
        self.assertTrue(window.isVisible())
        worker.halt.assert_called_once()
        worker.wait.assert_called_once_with(500)
        worker.isRunning.return_value = False
        window._thread_finished()
        self.assertFalse(window.isVisible())

    def test_gaussmeter_retains_handle_until_driver_reports_it_released(self):
        backend = _Gm0GaussmeterBackend.__new__(_Gm0GaussmeterBackend)
        backend._handle = 2
        backend.connected = True
        backend._driver = Mock()
        backend._driver.gm0_killgm.return_value = 0
        backend._driver.gm0_getconnect.side_effect = [1, -1]
        with self.assertRaises(GaussmeterConnectionError):
            backend.disconnect()
        self.assertEqual(backend._handle, 2)
        backend.disconnect()
        backend.disconnect()
        self.assertEqual(backend._handle, -1)
        self.assertEqual(backend._driver.gm0_killgm.call_args_list, [call(2), call(2)])

    def test_vrm_close_cancels_read_delay_and_retries_serial_release(self):
        client = SquidSerialClient(read_delay_s=60)
        entered, stop = Event(), Event()
        client._serial = Mock(is_open=True)
        actual_wait = stop.wait
        stop.wait = lambda seconds: (entered.set(), actual_wait(seconds))[1]
        outcomes = []

        def read():
            try:
                client.read_xyz_cancellable(stop)
            except SquidReadCancelled:
                outcomes.append("stopped")

        worker = Thread(target=read)
        worker.start()
        try:
            self.assertTrue(entered.wait(1))
        finally:
            stop.set()
            worker.join(1)
        self.assertEqual(outcomes, ["stopped"])
        client._serial.write.assert_not_called()
        transport = client._serial
        transport.close.side_effect = OSError("Port busy")
        with self.assertRaises(OSError):
            client.disconnect()
        self.assertIs(client._serial, transport)
        transport.close.side_effect = lambda: setattr(transport, "is_open", False)
        client.disconnect()
        self.assertIsNone(client._serial)

    def test_vrm_calibration_path_stays_stable_across_unpack_directories(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            with patch.dict("os.environ", {"RAPID_STATION_DATA_DIR": str(root / "station")}):
                paths = []
                for launch in ("launch1", "launch2"):
                    bundled = root / launch / "VB6" / "Paleomag_v3.INI"
                    bundled.parent.mkdir(parents=True)
                    bundled.write_bytes(b"calibration")
                    with patch.object(sys, "_MEIPASS", str(root / launch), create=True):
                        paths.append(stable_calibration_path(bundled))
            self.assertEqual(paths[0], paths[1])
            self.assertEqual(paths[0].read_bytes(), b"calibration")
            self.assertTrue(paths[0].is_relative_to(root / "station"))

    def test_vrm_window_cancels_baseline_before_closing_port(self):
        def controls(window):
            window.baseline_btn = QtWidgets.QPushButton(window)
            window.baseline_btn.clicked.connect(window._take_baseline)
            window.start_btn = QtWidgets.QPushButton(window)
            window.read_delay_spin = QtWidgets.QDoubleSpinBox(window)
            window.status_label = QtWidgets.QLabel(window)
            window.console_output = QtWidgets.QPlainTextEdit(window)
            window.unit_combo = QtWidgets.QComboBox(window)
            window.cal_x, window.cal_y, window.cal_z, window.range_fact_spin = (
                QtWidgets.QDoubleSpinBox(window) for _ in range(4)
            )

        with (patch("vrm_logger.app.load_config", return_value=AppConfig()),
              patch("vrm_logger.app.load_handoff_context", return_value={"association_status": "unassociated"}),
              patch.object(VrmWindow, "_build_ui", controls),
              patch.object(VrmWindow, "_apply_style"),
              patch.object(VrmWindow, "_load_into_widgets"),
              patch.object(VrmWindow, "_refresh_plot_units"),
              patch.object(VrmWindow, "_save_from_widgets")):
            window = VrmWindow(persist_layout=False)
            self.addCleanup(delete_window, window)
            client = SquidSerialClient()
            transport = client._serial = Mock(is_open=True)
            transport.close.side_effect = lambda: setattr(transport, "is_open", False)
            window._client = client
            window.read_delay_spin.setValue(60)
            window.show()
            window.baseline_btn.click()
            self.assertIsNotNone(window._baseline_stop)
            self.assertFalse(window.close())
            wait_until(lambda: not window.isVisible())
            transport.write.assert_not_called()
            transport.close.assert_called_once()

    def test_webcam_close_retries_and_disconnect_is_idempotent(self):
        with patch.object(QtMultimedia.QMediaDevices, "videoInputs", return_value=[]):
            widget = WebcamWidget()
        self.addCleanup(delete_window, widget)
        camera = widget._camera = Mock()
        camera.isActive.side_effect = [True, False]
        event = QtGui.QCloseEvent()
        with patch("webcam_viewer.app.ask_close_unverified", return_value="retry") as ask:
            widget.closeEvent(event)
        self.assertTrue(event.isAccepted())
        ask.assert_called_once()
        self.assertTrue(widget.disconnect_camera())
        self.assertEqual(camera.stop.call_count, 2)
        camera.deleteLater.assert_called_once()
