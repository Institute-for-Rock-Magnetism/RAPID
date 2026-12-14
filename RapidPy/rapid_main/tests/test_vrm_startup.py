"""Offscreen VRM startup, with isolated settings and fake serial transports."""
from datetime import date
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets

from vrm_logger import app, config, squid_serial
from vrm_logger.designs.common import create_controls


class FakePort:
    def __init__(self, bench, port=None, **settings):
        self.bench = bench
        self.port = port
        self.settings = settings
        self.is_open = False
        self.commands = []
        self.reply = b""
        if port is not None:
            self.open()

    def open(self):
        self.bench.attempts.append(self)
        self.thread = get_ident()
        self.lines = getattr(self, "dtr", None), getattr(self, "rts", None)
        if self.port in self.bench.busy:
            raise PermissionError("Port in use")
        self.is_open = True

    def close(self):
        self.is_open = False

    def reset_input_buffer(self):
        self.reply = b""

    def reset_output_buffer(self):
        pass

    def write(self, frame):
        self.commands.append(frame)
        self.bench.writing.set()
        self.bench.allow_write.wait(2)
        if frame == b"\rXSC\r":
            self.reply = b"+12\r"
        elif frame == b"\rXSD\r":
            self.reply = b"-.4E-2\r" if self.port == self.bench.squid else b"error 42\r"
        return len(frame)

    def read(self, count):
        chunk, self.reply = self.reply[:count], self.reply[count:]
        return chunk


class StartupWindow(app.MainWindow):
    def _build_legacy_ui(self):
        # Exercise the actual controls and signals without a native graphics scene.
        create_controls(self)
        for name in ("plot", "_abs_axis", "curve_x", "curve_y", "curve_z"):
            setattr(self, name, Mock())

    def _apply_style(self):
        pass


class VrmStartupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.station = self.root / "station.json"
        self.enterContext(patch.dict(os.environ, RAPID_CONFIG=str(self.station)))
        self.enterContext(patch.object(config, "CONFIG_FILE", self.root / "vrm.json"))
        config.save_config(config.AppConfig(output_file=str(self.root / "old.csv")))
        self.enterContext(patch.object(app, "_auto_find_ini", return_value=None))
        self.enterContext(patch.object(app, "load_handoff_context", return_value={
            "association_status": "standalone", "intended_output_dir": str(self.root),
        }))
        self.day = self.enterContext(patch.object(app, "date"))
        self.day.today.return_value = date(2026, 12, 31)
        self.devices = []
        self.busy = set()
        self.attempts = []
        self.writing = Event()
        self.allow_write = Event()
        self.allow_write.set()
        self.squid = "COM9"
        self.enumerate = self.enterContext(patch.object(
            app.list_ports, "comports", side_effect=lambda: [SimpleNamespace(device=p) for p in self.devices],
        ))
        self.serial = self.enterContext(patch("serial.Serial", side_effect=lambda **kw: FakePort(self, **kw)))

    def wait(self, done):
        until = monotonic() + 5
        while not done() and monotonic() < until:
            self.qt.processEvents()
            sleep(0.005)
        self.assertTrue(done())

    def window(self, **kwargs):
        window = StartupWindow(persist_layout=False, **kwargs)

        def cleanup():
            if not window._closing:
                window.close()
            self.wait(lambda: window._search_stop is None and window._thread is None)
            window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.Type.DeferredDelete)

        self.addCleanup(cleanup)
        return window

    def test_search_order_exclusions_single_open_and_save(self):
        config.save_config(config.AppConfig(port="com8"))
        self.station.write_text(json.dumps({
            "squid": {"port": "COM7"}, "motor_station": {"ports": {"turning": r"\\.\COM01"}},
            "vacuum": {"port": "COM2"}, "susceptibility": {"port": "COM3"},
            "changer": {"port": "COM4"}, "hirst_meter_profile": {"serial_port": 5},
        }))
        self.devices = [f"COM{i}" for i in range(1, 10)] + ["com06"]
        self.busy = {"COM8"}
        w = self.window()
        self.assertFalse(w.find_btn.isEnabled())
        self.wait(lambda: w._search_stop is None)
        self.assertEqual([p.port for p in self.attempts], ["COM8", "COM7", "COM6", "COM9"])
        for p in self.attempts:
            self.assertNotEqual(p.thread, get_ident())
            self.assertEqual(p.lines, (False, False))
            self.assertFalse(p.settings["rtscts"] or p.settings["dsrdtr"])
            self.assertTrue(p.settings["exclusive"])
            self.assertEqual(p.settings["baudrate"], 1200)
            self.assertEqual(p.is_open, p.port == "COM9")
            self.assertIn(p.port, w.console_output.toPlainText())
        self.assertIn("busy", w.console_output.toPlainText())
        self.assertEqual(self.attempts[-1].commands, [b"\rALC\r", b"\rALD\r", b"\rXSC\r", b"\rXSD\r"])
        self.assertEqual(w.status_label.text(), "Found SQUID on COM9 - connected")
        self.assertEqual(w.port_combo.currentText(), "COM9")
        self.assertEqual(config.load_config().port, "COM9")
        self.assertTrue(w._client.is_connected)
        self.assertFalse(w.find_btn.isEnabled())
        self.assertIsNone(w._baseline_raw)
        self.assertIsNone(w._thread)
        w.disconnect_btn.click()
        self.assertTrue(w.find_btn.isEnabled())
        self.assertFalse(self.attempts[-1].is_open)

    def test_station_squid_port_is_checked_even_when_also_assigned_elsewhere(self):
        self.station.write_text(json.dumps({
            "squid": {"port": "COM1"}, "motor_station": {"ports": {"updown": "COM1", "x": "COM3"}},
        }))
        self.devices = ["COM1", "COM3"]
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual([p.port for p in self.attempts], ["COM1"])
        self.assertIn("also assigned to another RAPID device", w.console_output.toPlainText())

    def test_remembered_port_assigned_to_a_motor_is_not_probed(self):
        config.save_config(config.AppConfig(port="COM3"))
        self.station.write_text(json.dumps({"motor_station": {"ports": {"x": "COM3"}}}))
        self.devices = ["COM3"]
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual(self.attempts, [])

    def test_without_station_assignments_only_the_remembered_port_is_checked(self):
        config.save_config(config.AppConfig(port="COM4"))
        self.station.unlink(missing_ok=True)
        self.devices = ["COM1", "COM4", "COM5"]
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual([p.port for p in self.attempts], ["COM4"])

    def test_no_match_manual_flow_then_find_again(self):
        config.save_config(config.AppConfig(port="COM2"))
        self.station.write_text('{"motor_station":{"ports":{"updown":"COM2"}}}')
        self.devices = ["COM1", "COM2"]
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual([p.port for p in self.attempts], ["COM1"])
        self.assertFalse(w._client.is_connected)
        self.assertFalse(self.attempts[0].is_open)
        self.assertEqual(w.status_label.text(), "SQUID not found - choose the port and Connect")
        self.assertTrue(w.find_btn.isEnabled())
        self.devices = ["COM9"]
        w.refresh_btn.click()
        w.port_combo.setCurrentText("COM9")
        w.connect_btn.click()
        self.assertTrue(w._client.is_connected)
        self.assertFalse(w.find_btn.isEnabled())
        w.disconnect_btn.click()
        w.find_btn.click()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual(w.status_label.text(), "Found SQUID on COM9 - connected")

    def test_close_during_probe(self):
        self.station.write_text('{"squid": {"port": "COM1"}}')
        self.devices = ["COM1", "COM2"]
        self.allow_write.clear()
        w = self.window()
        self.assertTrue(self.writing.wait(2))
        self.assertFalse(w.close())
        self.allow_write.set()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual(len(self.attempts), 1)
        self.assertEqual(self.attempts[0].commands, [b"\rALC\r"])
        self.assertFalse(self.attempts[0].is_open)
        self.assertIn("serial port closed", w.status_label.text())
        self.assertEqual(config.load_config().port, "")

    def test_scan_stops_at_deadline(self):
        self.devices = ["COM1", "COM2"]
        with patch.object(squid_serial, "time") as clock:
            clock.monotonic.side_effect = [1, 11]
            self.assertEqual(squid_serial.SquidSerialClient().find_squid("", Event(), lambda _: None),
                             (self.devices, ""))
        self.serial.assert_not_called()

    def test_unreadable_station_assignments_leave_manual_controls(self):
        self.station.write_text("{")
        self.devices = ["COM9"]
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.serial.assert_not_called()
        self.assertEqual(w.port_combo.currentText(), "COM9")
        self.assertTrue(w.connect_btn.isEnabled())
        self.assertIn("Cannot verify RAPID port assignments", w.console_output.toPlainText())

    def test_csv_folder_never_points_into_the_program_install(self):
        local = self.root / "LocalAppData"
        install = local / "Programs" / "RapidPy" / "versions" / "1"
        install.mkdir(parents=True)
        documents = self.root / "Documents" / "RapidPy VRM"
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(local)))
        self.enterContext(patch.object(config, "default_data_dir", return_value=documents))
        self.assertTrue(config.is_install_folder(install))
        self.assertTrue(config.is_install_folder(local / "Programs" / "RapidPy"))
        self.assertFalse(config.is_install_folder(local / "Programs" / "Other"))
        self.assertEqual(config.data_folder(""), documents)
        self.assertEqual(config.data_folder(install), documents)
        self.assertEqual(config.data_folder(self.root / "runs"), self.root / "runs")

        config.save_config(config.AppConfig(output_dir=str(install)))
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual(Path(w.file_edit.text()), documents / "VRM_2026-12-31.csv")
        w.file_edit.setText(str(install / "picked.csv"))
        w.close()
        self.assertEqual(config.load_config().output_dir, str(documents))

    def test_step_scale_opens_linear_even_after_a_log_run(self):
        config.save_config(config.AppConfig(output_file=str(self.root / "old.csv"), spacing_mode="Log"))
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual(w.spacing_combo.currentText(), "Linear")
        w.spacing_combo.setCurrentText("Log")
        self.assertEqual(w.spacing_combo.currentText(), "Log")

    def test_csv_collisions_and_only_folder_remembered(self):
        for suffix in ("", "_2"):
            (self.root / f"VRM_2026-12-31{suffix}.csv").touch()
        w = self.window()
        self.wait(lambda: w._search_stop is None)
        self.assertEqual(Path(w.file_edit.text()), self.root / "VRM_2026-12-31_3.csv")
        w.file_edit.setText(str(self.root / "runs" / "custom.csv"))
        w.close()
        self.assertNotIn("custom.csv", config.CONFIG_FILE.read_text())
        self.day.today.return_value = date(2027, 1, 1)
        reopened = self.window()
        self.assertEqual(Path(reopened.file_edit.text()), self.root / "runs" / "VRM_2027-01-01.csv")

    def test_simulated_midnight_only_changes_untouched_suggestion(self):
        for choice in ("auto", "type", "choose"):
            with self.subTest(choice=choice):
                self.day.today.return_value = date(2026, 12, 31)
                w = self.window(force_simulated=True)
                self.assertFalse(w.find_btn.isEnabled())
                self.assertEqual(Path(w.file_edit.text()), self.root / "VRM_2026-12-31.csv")
                if choice == "type":
                    w.file_edit.setText(str(self.root / "sample.csv"))
                if choice == "choose":
                    # Explicitly choosing even the suggestion makes it a user name.
                    with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=(w.file_edit.text(), "")):
                        w.browse_btn.click()
                expected = "VRM_2027-01-01.csv" if choice == "auto" else Path(w.file_edit.text()).name
                self.day.today.return_value = date(2027, 1, 1)
                w.baseline_btn.click()
                w.start_btn.click()
                self.assertEqual(Path(w.file_edit.text()), self.root / expected)
                output = w._session_record["output_path"]
                self.assertEqual(output.name, expected)
                self.assertEqual(output.parent.parent, self.root / "SIMULATED")
                self.assertFalse(w.find_btn.isEnabled())
                self.day.today.return_value = date(2027, 1, 2)
                w._start_logging()
                self.assertEqual(Path(w.file_edit.text()), self.root / expected)
                w.stop_btn.click()
                self.wait(lambda: w._thread is None)
        self.enumerate.assert_not_called()
        self.serial.assert_not_called()
