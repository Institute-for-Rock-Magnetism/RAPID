"""The instrument view mirrors reads and logs them without opening a port."""

import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6 import QtWidgets

from rapid_main.instrument_monitor import InstrumentMonitor, legacy_companion_motion
from rapid_main.magnetometer import AxisObservation, SquidObservation
from rapid_main.offline_profile import offline_profile
from rapidpy_common.hardware import MotorAxisConfig


class InstrumentMonitorTests(unittest.TestCase):
    def test_source_cup_follows_the_compiled_command_across_workflow_phases(self):
        from rapid_main.app import MainWindow
        from rapid_main.queue_compiler import QueueCommand
        from rapidpy_common.sample_tray import tray_logical_position

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with TemporaryDirectory() as directory, offline_profile(Path(directory)):
            window = MainWindow()
            window._set_show_startup_guide(False)
            window.show()
            try:
                panel = window._instrument_panel
                tray = panel.source_cup_widget
                window._queue_active = True
                window._queue_current_command = QueueCommand("Meas", 47, "site", "Specimen A")
                for phase in ("positioning", "measuring", "paused", "returning"):
                    window.set_flow_state(phase)
                    panel.refresh()
                    self.assertEqual(tray.accessibleDescription(), f"Cup 47 · Specimen A · {phase.capitalize()}")
                self.assertTrue(tray.isVisible())
                image = tray.grab().toImage()
                scale = image.devicePixelRatio()
                expected = (tray._centers[47] * scale).toPoint()
                empty = (tray._centers[46] * scale).toPoint()
                self.assertEqual(image.pixelColor(expected).name(), "#ffc56d")
                self.assertNotEqual(image.pixelColor(empty).name(), "#ffc56d")
                self.assertGreater(tray_logical_position(11)[0], tray_logical_position(1)[0])

                window._queue_current_command = QueueCommand("Meas", 12, "site", "Specimen B")
                window.set_flow_state("measuring")
                panel.refresh()
                self.assertEqual(tray.accessibleDescription(), "Cup 12 · Specimen B · Measuring")

                window._queue_current_command = QueueCommand("Holder", 46)
                panel.refresh()
                self.assertEqual(tray.accessibleDescription(), "No active queue cup")
                window._queue_current_command = QueueCommand("Meas", 12, "site", "Specimen B")
                window._queue_active = False
                panel.refresh()
                self.assertEqual(tray.accessibleDescription(), "No active queue cup")
            finally:
                window._queue_active = False
                window._shutdown_cleanup_requested = True
                window.close()
                window.deleteLater()
                app.processEvents()

    def test_records_axis_volts_and_calibrated_moment_without_replacing_existing_log(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "baseline.csv"
            monitor = InstrumentMonitor()
            recording = monitor.record(path)
            observation = SquidObservation("zero-before", 0, (
                AxisObservation("X", 2, .2, calibration=2.),
                AxisObservation("Y", -1, .4, calibration=-3.),
                AxisObservation("Z", 0, -.1, calibration=4.),
            ), completed_iso="2026-11-28T00:00:00+00:00")
            monitor.position(MotorAxisConfig("UpDown", 3, 3), 0., -235)
            monitor.observation(observation, .01)
            monitor.publish("measurement", simulated=False, moment=(1., 2., 3.))
            recording.stop()
            recording.thread.join(3)
            self.assertFalse(recording.thread.is_alive())
            self.assertFalse(recording.error)
            self.assertEqual(monitor.snapshot()[1], {"UpDown": -235})
            with path.open(newline="", encoding="utf-8") as stream:
                zero, measurement = tuple(csv.DictReader(stream))
            self.assertEqual(zero["source"], "zero-before")
            self.assertEqual(float(zero["x_dvm_v"]), .2)
            self.assertAlmostEqual(float(zero["x_emu"]), -.044)
            self.assertEqual(measurement["z_dvm_v"], "")
            before = path.read_bytes()
            duplicate = monitor.record(path)
            duplicate.stop()
            duplicate.thread.join(3)
            self.assertTrue(duplicate.error)
            self.assertEqual(path.read_bytes(), before)

    def test_main_window_readout_and_one_click_practice_logging(self):
        from rapid_main.app import MainWindow

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with TemporaryDirectory() as directory, offline_profile(Path(directory)):
            window = MainWindow()
            window._set_show_startup_guide(False)
            window.show()
            try:
                panel = window._instrument_panel
                panel._record.click()
                recording = panel._log
                window._observe_idle_squid()
                _, sample = window._instrument_monitor.snapshot()[0]
                self.assertTrue(sample.simulated)
                self.assertIsNotNone(sample.volts)
                self.assertIsNotNone(sample.moment_emu)
                window.set_flow_state("treating")
                panel.refresh()
                self.assertIn("SQUID emu", panel._values.text())
                self.assertEqual(panel.presenter.view.snapshot.workflow.phase, "treating")
                self.assertTrue(panel.isVisible())
                panel._record.click()
                recording.thread.join(3)
                self.assertFalse(recording.error)
                self.assertEqual(recording.count, 1)
                self.assertEqual(recording.path.parent.name, "SIMULATED")
            finally:
                window._shutdown_cleanup_requested = True
                window.close()
                window.deleteLater()
                app.processEvents()


class LegacyContractTests(unittest.TestCase):
    def test_matches_legacy_motion_bytes(self):
        from rapid_main.config import AppConfig
        from rapid_main.panels.instrument_monitor import InstrumentMonitorPanel

        def compact(value):
            return json.dumps(value, separators=(",", ":")).encode()

        absent = AppConfig()
        partial = AppConfig()
        partial.motion.sample_bottom = -100
        partial.susceptibility.coil_position = -20
        partial.motor_station.lift_floor_counts = -50
        xy = AppConfig()
        xy.motion.sample_bottom = -100
        xy.motion.sample_top = -50
        xy.motion.meas_pos = -300
        xy.motor_station.lift_floor_counts = -350
        xy.motor_station.use_xy_table = True
        xy.motor_station.controller = {"turning_motor_full_rotation": 3600}
        xy.motor_station.xy_positions = {"1": [-100, 400], "2": [100, 400], "invalid": [1]}
        chain = AppConfig()
        chain.motor_station.use_xy_table = False
        chain.motor_station.hole_slot = 17
        chain.motor_station.controller = {"turning_motor_full_rotation": -100}
        fixtures = (
            (absent, {"UpDown": -1, "Turning": 12},
             b'{"lift_fraction":null,"turn_degrees":null,"tray_mode":"xy","tray_xy":null,"clearance_slot":46}'),
            (partial, {"UpDown": -1000},
             b'{"lift_fraction":0.11764705882352941,"turn_degrees":null,"tray_mode":"xy","tray_xy":null,"clearance_slot":46}'),
            (xy, {"UpDown": -350, "Turning": 4500, "ChangerX": 150, "ChangerY": 600},
             b'{"lift_fraction":1.0,"turn_degrees":270.0,"tray_mode":"xy","tray_xy":[1.0,0.0],"clearance_slot":46}'),
            (chain, {"Turning": -125},
             b'{"lift_fraction":null,"turn_degrees":270.0,"tray_mode":"chain","tray_xy":null,"clearance_slot":17}'),
        )
        for config, counts, expected in fixtures:
            with self.subTest(tray_mode=config.motor_station.use_xy_table, counts=counts):
                panel = SimpleNamespace(_config=lambda: config)
                existing = InstrumentMonitorPanel.companion_motion(panel, counts)
                self.assertEqual(compact(existing), expected)
                self.assertEqual(compact(legacy_companion_motion(config, counts)), expected)
        xy.motor_station.xy_positions = {"1": [100, 100], "2": [200, 200]}
        self.assertEqual(legacy_companion_motion(xy, {"ChangerX": 150, "ChangerY": -100})["tray_xy"], (0., -1.))

    def test_baseline_csv_bytes_include_empty_channels_and_simulation_flag(self):
        timestamp = "2026-11-28T00:00:00+00:00"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "baseline.csv"
            monitor = InstrumentMonitor()
            recording = monitor.record(path)
            observation = SquidObservation("zero-before", 0., (
                AxisObservation("X", 1., .5, calibration=2.),
                AxisObservation("Y", -1., .5, calibration=-4.),
                AxisObservation("Z", 0., -.5, calibration=4.),
            ), completed_iso=timestamp)
            monitor.observation(observation, .5)
            monitor.publish("measurement", simulated=True, timestamp=timestamp, moment=(1., 2., 3.))
            monitor.publish("raw", simulated=False, timestamp=timestamp, volts=(.1, .2, .3))
            recording.stop()
            recording.thread.join(3)
            self.assertFalse(recording.thread.is_alive())
            self.assertFalse(recording.error)
            self.assertEqual(path.read_bytes(), (
                b"timestamp_utc,source,simulated,x_dvm_v,y_dvm_v,z_dvm_v,x_emu,y_emu,z_emu\r\n"
                b"2026-11-28T00:00:00+00:00,zero-before,False,0.5,0.5,-0.5,-1.5,-1.0,1.0\r\n"
                b"2026-11-28T00:00:00+00:00,measurement,True,,,,1.0,2.0,3.0\r\n"
                b"2026-11-28T00:00:00+00:00,raw,False,0.1,0.2,0.3,,,\r\n"
            ))
