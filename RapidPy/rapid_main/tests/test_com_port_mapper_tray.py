from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtWidgets
from com_port_mapper.com_port_mapper import app as mapper, tray_ports
from rapid_main.config import AppConfig
from rapid_main.legacy_ini import import_vb6_ini


class TrayPortTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / 'profile.json'
        self.enterContext(patch.dict(os.environ, RAPID_CONFIG=str(self.path)))
        config = AppConfig()
        config.general.nocomm = True
        config.vacuum.port = ''
        config.squid.baud = 9600
        station = config.motor_station
        station.use_xy_table = True
        station.xy_positions = {'46': [0, 39]}
        station.controller = {'slot_max': 100}
        station.addresses = dict.fromkeys(tray_ports.AXES, 2)
        station.ports = dict.fromkeys(tray_ports.AXES, 'COM1')
        config.save()
        self.original = self.path.read_bytes()
        self.assignments = dict(squid='com1', changer_x='COM3', changer_y='COM4', updown='COM5', turning='COM6')

    def test_tray_option_never_constructs_the_auto_sweeping_window(self):
        with (patch.object(mapper.sys, 'argv', ['main.py', '--tray-ports']),
              patch.object(mapper.QtWidgets, 'QApplication'),
              patch('rapidpy_common.gui_gc.install'),
              patch.object(mapper, 'apply_window_bounds_guard'),
              patch.object(mapper, 'apply_glassmorphism_theme'),
              patch.object(mapper, 'set_app_icon'),
              patch('rapidpy_common.updates.start_module_updates'),
              patch.object(mapper, 'MainWindow', side_effect=AssertionError('automatic sweep')),
              patch.object(tray_ports, 'TrayPortsDialog') as dialog):
            mapper.main()
        dialog.assert_called_once_with()

    def test_imported_tray_routing_matches_bench_plan(self):
        config = AppConfig()
        import_vb6_ini(config, Path(__file__).resolve().parents[3] / 'VB6/settings/Paleomag_v3.INI')
        config.general.nocomm = True
        config.susceptibility.enabled = False
        result = tray_ports.tray_settings(json.dumps(asdict(config)), self.assignments)
        self.assertEqual(result['motor_station']['ports'], config.motor_station.ports)
        self.assertEqual(result['motor_station']['addresses'], config.motor_station.addresses)
        self.assertEqual(result['motor_station']['baud'], config.motor_station.baud)
        self.assertEqual(result['squid']['port'], config.squid.port)
        self.assertEqual(result['squid']['baud'], config.squid.baud)
        self.assertEqual(result['vacuum']['port'], '')
        self.assertFalse(result['vacuum']['output_only_approved'])

    def test_offline_form_rejects_duplicates_and_saves_only_reviewed_ports(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with patch.object(tray_ports, 'list_serial_ports', return_value=[]):
            dialog = tray_ports.TrayPortsDialog()
        self.addCleanup(dialog.deleteLater)
        save = dialog.findChild(QtWidgets.QPushButton)
        self.assertFalse(save.isEnabled())
        self.assertTrue(any('Duplicate COM1' in label.text() for label in dialog.findChildren(QtWidgets.QLabel)))
        for field, value in zip(dialog.findChildren(QtWidgets.QLineEdit), self.assignments.values(), strict=True):
            field.setText(value)
        self.assertTrue(save.isEnabled())
        with patch.object(QtWidgets.QMessageBox, 'warning', side_effect=AssertionError):
            save.click()
        saved = json.loads(self.path.read_bytes())
        expected = json.loads(self.original)
        expected['squid'].update(port='COM1', baud=1200)
        expected['changer']['port'] = 'COM3'
        expected['motor_station'].update(ports={k: self.assignments[k] for k in tray_ports.AXES},
                                         baud=57600, addresses=dict.fromkeys(tray_ports.AXES, 16))
        self.assertEqual(saved, expected)

    def test_stale_file_missing_map_live_mode_and_vacuum_conflict(self):
        for section, change in [('general', dict(nocomm=False)), ('motor_station', dict(xy_positions={})),
                                ('vacuum', dict(port=r'\\.\COM1', enabled=True))]:
            invalid = json.loads(self.original)
            invalid[section].update(change)
            with self.assertRaises(ValueError):
                tray_ports.tray_settings(json.dumps(invalid), self.assignments)
        self.path.write_bytes(self.original + b' ')
        with self.assertRaisesRegex(ValueError, 'changed'):
            tray_ports.save_ports(self.path, self.original, self.assignments)
        self.assertEqual(self.path.read_bytes(), self.original + b' ')
