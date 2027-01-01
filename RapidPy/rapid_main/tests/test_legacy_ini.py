"""Tests for VB6 legacy INI import migration."""
from __future__ import annotations

import os
import sys
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from rapid_main.config import AppConfig
from rapid_main.legacy_ini import import_vb6_ini
from rapidpy_common.relay_wiring import load_relay_wiring


class TestLegacyIniImport(unittest.TestCase):
    def test_vb6_csd_limit_replaces_the_saved_one_only_when_valid(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "station.ini"
            cfg = AppConfig()
            self.assertEqual(cfg.measurement_checks.csd_limit_deg, 8.0)
            path.write_text("[Magnetometry]\nRemeasureCSDThreshold= 5\n")
            report = import_vb6_ini(cfg, path)
            self.assertEqual(cfg.measurement_checks.csd_limit_deg, 5.0)
            self.assertIn("Magnetometry.RemeasureCSDThreshold -> measurement_checks.csd_limit_deg", report.mapped_fields)
            for bad in ("0", "-1", "abc", "nan", "200"):
                path.write_text(f"[Magnetometry]\nRemeasureCSDThreshold= {bad}\n")
                report = import_vb6_ini(cfg, path)
                self.assertEqual(cfg.measurement_checks.csd_limit_deg, 5.0)
                self.assertTrue(any("stays 5°" in warning for warning in report.warnings), report.warnings)
            path.write_text("[COMPorts]\nCOMPortSquids= 1\n")
            import_vb6_ini(cfg, path)
            self.assertEqual(cfg.measurement_checks.csd_limit_deg, 5.0)

    def test_legacy_relay_masks_seed_only_the_shared_unconfirmed_wiring(self):
        from settings_editor.settings_editor.app import (
            document_from_json_payload, document_to_json_payload, load_ini_document, save_ini_document,
        )
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, RAPID_STATION_DATA_DIR=directory):
            path = Path(directory) / "station.ini"
            path.write_text("[Channels]\nAFAxialRelay=DO-1-CH4\nAFTransRelay=DO-1-CH5\nIRMRelay=DO-1-CH0\n")
            cfg = AppConfig()
            import_vb6_ini(cfg, path)
            self.assertEqual((cfg.af_demag.axial_relay_mask, cfg.af_demag.transverse_relay_mask), (3, 5))
            self.assertEqual(cfg.pulse_irm.irm_relay_bit, -1)

            document = load_ini_document(path)
            entries = {entry.key: entry for entry in document.sections[0].entries}
            self.assertNotIn("AFAxialRelayMask", entries)
            self.assertNotIn("AFTransRelayMask", entries)
            path.write_text(path.read_text() + "AFAxialRelayMask=17\nAFTransRelayMask=5\n")
            document = load_ini_document(path)
            payload = json.loads(json.dumps(document_to_json_payload(document)))
            save_ini_document(document_from_json_payload(payload), path)
            import_vb6_ini(cfg, path)
            saved = Path(directory) / "config.json"
            cfg.save(saved)
            cfg = AppConfig.load(saved)
            self.assertEqual((cfg.af_demag.axial_relay_mask, cfg.af_demag.transverse_relay_mask), (17, 5))
            self.assertNotIn("axial_relay_mask", json.loads(saved.read_text())["af_demag"])
            self.assertFalse(load_relay_wiring().confirmed)
            saved.write_text(json.dumps({"af_demag": {"axial_relay_mask": 3, "transverse_relay_mask": 5}}))
            cfg = AppConfig.load(saved)
            self.assertEqual((cfg.af_demag.axial_relay_mask, cfg.af_demag.transverse_relay_mask), (17, 5))

    def test_import_from_paleomag_v3_ini(self) -> None:
        ini_path = Path(__file__).resolve().parents[3] / "VB6" / "settings" / "Paleomag_v3.INI"
        cfg = AppConfig()
        report = import_vb6_ini(cfg, ini_path)

        self.assertEqual(cfg.general.operator, "kateakin")
        self.assertEqual(cfg.general.data_dir, "C:\\Dropbox\\Hargraves_Data\\")
        self.assertEqual(cfg.general.backup_dir, "c")
        self.assertEqual(cfg.general.sample_dir, "C:\\Users\\RockMagnetometer\\Desktop\\PaleoMag 2013\\Settings")

        self.assertEqual(cfg.squid.port, "COM1")
        self.assertEqual(cfg.motor_station.lift_counts_per_cm, 961.)
        self.assertEqual(cfg.motor_station.lift_min_counts, -120000)
        self.assertEqual(cfg.motor_station.lift_floor_counts, -148955)
        # COMPortVacuum=-1 disables serial vacuum on this VB6 profile.
        self.assertEqual((cfg.vacuum.port, cfg.vacuum.baud), ("", 9600))
        self.assertEqual(cfg.changer.port, "COM3")
        self.assertEqual(cfg.susceptibility.port, "COM7")
        self.assertEqual(cfg.susceptibility.baud, 1200)
        self.assertEqual(cfg.susceptibility.parity, "N")
        self.assertEqual(cfg.susceptibility.bytesize, 8)
        self.assertEqual(cfg.susceptibility.stopbits, 2.0)
        self.assertEqual(cfg.susceptibility.coil_position, -22700)
        self.assertFalse(cfg.susceptibility.enabled)
        self.assertAlmostEqual(cfg.susceptibility.scale_factor, 1.0)
        self.assertAlmostEqual(cfg.susceptibility.moment_factor_cgs, 0.0000097914)

        self.assertAlmostEqual(cfg.calibration.cal_x, 2.2792, places=5)
        self.assertAlmostEqual(cfg.calibration.cal_y, -2.2940, places=5)
        self.assertAlmostEqual(cfg.calibration.cal_z, 1.6717, places=5)
        self.assertAlmostEqual(cfg.calibration.range_factor, 1e-5, places=12)
        self.assertAlmostEqual(cfg.squid.settle_time, 1.0, places=3)

        self.assertAlmostEqual(cfg.af_demag.settle, 90.0, places=3)
        self.assertEqual(cfg.af_demag.ramp_speed, "Slow (3 Hz)")

        self.assertAlmostEqual(cfg.irm_arm.arm_bias_max_mT, 1.01, places=3)
        self.assertAlmostEqual(cfg.irm_arm.arm_voltage_per_mT, 2.08, places=3)
        self.assertAlmostEqual(cfg.irm_arm.arm_voltage_max, 2.1, places=3)
        self.assertEqual(cfg.irm_arm.arm_peak_af, 100)
        self.assertEqual(cfg.irm_arm.arm_bias, .05)
        self.assertEqual((cfg.irm_arm.arm_board, cfg.irm_arm.arm_dac_channel, cfg.irm_arm.arm_gate_bit), (0,0,0))
        self.assertAlmostEqual(cfg.irm_arm.irm_max_field, 1200.0, places=3)
        self.assertEqual(cfg.irm_arm.irm_axis, "Y")

        self.assertTrue(cfg.vacuum.auto_pump)
        self.assertEqual(cfg.changer.speed_z, 15.0)
        self.assertEqual(cfg.motor_station.hole_slot, 46)
        self.assertEqual(cfg.motor_station.ports, {"changer_x": "COM3", "changer_y": "COM4", "updown": "COM5", "turning": "COM6"})
        self.assertEqual(set(cfg.motor_station.addresses.values()), {16})
        self.assertTrue(cfg.motor_station.use_xy_table)
        self.assertEqual(cfg.motor_station.xy_home, [-3, -2])
        self.assertEqual(cfg.motor_station.xy_positions['1'], [9590, -11916])
        self.assertEqual(cfg.motor_station.xy_positions['46'], [0, 39])
        self.assertEqual(len(cfg.motor_station.xy_positions), 100)

        self.assertIn("Program.LastLogin -> general.operator", report.mapped_fields)
        self.assertTrue(any("AFRampRate" in item for item in report.mapped_fields))
        self.assertTrue(any("COMPortSusceptibility" in item for item in report.mapped_fields))

    def test_xy_import_never_rounds_or_defaults_an_incomplete_coordinate_pair(self):
        text = '''[XYTable]
UseXYTableAPS=invalid
XYHomeX=-3
XY1X=1.2
XY1Y=4
XY2X=2147483648
XY2Y=4
XY3X=0
XY4X=nan
XY4Y=4
XY5X=0
XY5Y=39
'''
        config = AppConfig()
        config.motor_station.xy_positions = {'1': [500, 600]}
        config.motor_station.xy_home = [0, 0]
        config.motor_station.use_xy_table = True
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'station.ini'
            path.write_text(text)
            report = import_vb6_ini(config, path)
        self.assertIsNone(config.motor_station.use_xy_table)
        self.assertEqual(config.motor_station.xy_home, [])
        self.assertEqual(config.motor_station.xy_positions, {'5': [0, 39]})
        self.assertTrue(any('coordinate pair required' in warning for warning in report.warnings))

    def test_xy_calibration_survives_config_roundtrip(self):
        config = AppConfig()
        path = Path(__file__).resolve().parents[3] / 'VB6' / 'settings' / 'Paleomag_v3.INI'
        import_vb6_ini(config, path)
        with tempfile.TemporaryDirectory() as directory:
            saved = Path(directory) / 'config.json'
            config.save(saved)
            restored = AppConfig.load(saved)
        self.assertEqual(restored.motor_station.xy_positions, config.motor_station.xy_positions)
        self.assertEqual(restored.motor_station.xy_home, [-3, -2])
        self.assertTrue(restored.motor_station.use_xy_table)
        self.assertEqual(restored.motor_station.lift_min_counts, -120000)
        self.assertEqual(restored.motor_station.lift_floor_counts, -148955)

    def test_new_partial_station_import_cannot_reuse_previous_geometry_or_wiring(self):
        config = AppConfig()
        original = Path(__file__).resolve().parents[3] / 'VB6' / 'settings' / 'Paleomag_v3.INI'
        import_vb6_ini(config, original)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'different.ini'
            path.write_text('[COMPorts]\nCOMPortChanger=9\n[SampleChanger]\nSlotMin=1\n')
            import_vb6_ini(config, path)
        self.assertEqual(config.motor_station.ports, {'changer_x': 'COM9'})
        self.assertEqual(config.motor_station.addresses, {})
        self.assertEqual(set(config.motor_station.controller), {'slot_min', 'sample_height'})
        self.assertEqual(config.motor_station.hole_slot, 0)
        self.assertIsNone(config.motor_station.use_xy_table)
        self.assertEqual(config.motor_station.xy_positions, {})
        self.assertEqual(config.motor_station.xy_home, [])
        self.assertIsNone(config.motor_station.lift_min_counts)
        self.assertIsNone(config.motor_station.lift_floor_counts)

    def test_nonintegral_and_positive_lift_limits_are_rejected(self):
        config = AppConfig()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'limits.ini'
            path.write_text('[SteppingMotor]\nMinUpDownPos=-120000.75\nFloorPos=148955\n')
            report = import_vb6_ini(config, path)
        self.assertIsNone(config.motor_station.lift_min_counts)
        self.assertIsNone(config.motor_station.lift_floor_counts)
        for key in ('MinUpDownPos', 'FloorPos'):
            self.assertIn(f'SteppingMotor.{key}: a negative integer controller count is required', report.warnings)

    def test_invalid_numbers_are_defaulted_with_warnings(self) -> None:
        ini_text = """[Program]
LastLogin=operator1

[MagnetometerCalibration]
XCal=bad

[AF]
AFWait=bad
AFRampRate=bad

[COMPorts]
COMPortSquids=0

[IRMAxial]
IRMAxialVoltMax=bad

[IRMTrans]
IRMTransVoltMax=not_a_number

[SampleChanger]
HoleSlotNum=bad
"""
        with tempfile.TemporaryDirectory() as td:
            ini_path = Path(td) / "legacy.ini"
            ini_path.write_text(ini_text, encoding="utf-8")

            cfg = AppConfig()
            report = import_vb6_ini(cfg, ini_path)

        self.assertEqual(cfg.general.operator, "operator1")
        self.assertEqual(cfg.af_demag.settle, 1.5)
        self.assertEqual(cfg.af_demag.ramp_speed, "Medium (8 Hz)")
        self.assertEqual(cfg.squid.port, "COM1")
        self.assertEqual(cfg.irm_arm.irm_axis, "Z (up-axis)")
        self.assertIn("MagnetometerCalibration.XCal", "\n".join(report.warnings))
        self.assertIn("AFWait", "\n".join(report.warnings))

    def test_port_import_preserves_disabled_vacuum_and_bridge_fallback_framing(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.ini"
            path.write_text("[COMPorts]\nCOMPortVacuum=-1\nCOMPortSusceptibility=7\n")
            config = AppConfig()
            config.vacuum.port = "COM1"
            config.vacuum.baud = 1200
            config.susceptibility.parity = "E"
            config.susceptibility.bytesize = 7
            config.susceptibility.stopbits = 1
            import_vb6_ini(config, path)

            self.assertEqual((config.vacuum.port, config.vacuum.baud), ("", 9600))
            bridge = config.susceptibility
            self.assertEqual((bridge.port, bridge.baud, bridge.parity, bridge.bytesize, bridge.stopbits),
                             ("COM7", 9600, "N", 8, 2))

            path.write_text("[COMPorts]\nCOMPortVacuum=3\nCOMPortSusceptibility=-1\n")
            import_vb6_ini(config, path)
            self.assertEqual((config.vacuum.port, config.vacuum.baud), ("COM3", 9600))
            self.assertEqual(bridge.port, "")

    def test_dropoff_delay_import_is_finite_nonnegative_or_unaccepted(self):
        for raw, expected in (('1.2', 1.2), ('0', 0), ('-1', -1), ('nan', -1), ('bad', -1)):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'station.ini'
                path.write_text('[Vacuum]\nDropoffVacuumDelay=' + raw)
                config = AppConfig()
                report = import_vb6_ini(config, path)
                self.assertEqual(config.vacuum.dropoff_delay_s, expected)
                if expected == -1:
                    self.assertTrue(any('DropoffVacuumDelay' in warning for warning in report.warnings))


if __name__ == "__main__":
    unittest.main(verbosity=2)

