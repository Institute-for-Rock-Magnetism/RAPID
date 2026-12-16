"""Import a VB6 INI from another PC and use the ports and folders that exist here."""
from datetime import date
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtWidgets

from rapid_main import bench_ports
from rapid_main.config import AppConfig
from rapid_main.legacy_ini import import_vb6_ini
from rapid_main.panels.settings_panel import SettingsPanel

INI = Path(__file__).resolve().parents[3] / "VB6/settings/Paleomag_v3.INI"
HERE = {"x": "COM4", "y": "COM5", "z": "COM6", "turn": "COM7"}


class BenchPortsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.xyz, self.vrm = self.root / "xyz.json", self.root / "vrm.json"
        self.enterContext(patch.multiple(bench_ports, XYZ_PATH=self.xyz, VRM_PATH=self.vrm))
        self.config = AppConfig()
        import_vb6_ini(self.config, INI)

    def save(self, ports, squid="COM3"):
        self.xyz.write_text(json.dumps({"ports": ports}), encoding="utf-8")
        self.vrm.write_text(json.dumps({"port": squid}), encoding="utf-8")

    def test_ports_in_use_here_replace_the_ini_ports(self):
        self.save(HERE)
        changes = bench_ports.bench_port_changes(self.config)
        self.assertEqual([change[0] for change in changes],
                         ["changer_x", "changer_y", "updown", "turning", "squid"])
        bench_ports.apply_bench_ports(self.config, changes)
        self.assertEqual(self.config.motor_station.ports,
                         {"changer_x": "COM4", "changer_y": "COM5", "updown": "COM6", "turning": "COM7"})
        self.assertEqual((self.config.changer.port, self.config.squid.port), ("COM4", "COM3"))
        self.assertEqual(bench_ports.bench_port_changes(self.config), [])

    def test_missing_partial_or_conflicting_files_change_nothing(self):
        self.assertEqual(bench_ports.bench_port_changes(self.config), [])
        self.save({**HERE, "z": ""}, squid="")
        self.assertEqual(bench_ports.bench_port_changes(self.config), [])
        self.save(HERE, squid="COM6")  # The lift's port can't also be the SQUID's.
        self.assertNotIn("squid", [change[0] for change in bench_ports.bench_port_changes(self.config)])

    def test_import_keeps_nocomm_and_clears_the_old_pcs_folders(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.save(HERE)
        window = QtWidgets.QMainWindow()
        window.config = AppConfig()
        window.config.general.nocomm = True
        panel = SettingsPanel()
        window.setCentralWidget(panel)
        self.addCleanup(window.deleteLater)
        yes = QtWidgets.QMessageBox.StandardButton.Yes
        with (patch.object(QtWidgets.QFileDialog, "getOpenFileName", return_value=(str(INI), "")),
              patch.object(QtWidgets.QMessageBox, "question", return_value=yes) as ask,
              patch.object(QtWidgets.QMessageBox, "information") as done,
              patch.object(AppConfig, "save")):
            panel._import_vb6_ini()
        self.assertIn("Lift: COM5 in the file, COM6 in use here", ask.call_args.args[2])
        self.assertTrue(window.config.general.nocomm)
        self.assertEqual(window.config.motor_station.ports["updown"], "COM6")
        self.assertEqual(window.config.general.backup_dir, "")
        self.assertEqual(window.config.af_demag.bin_folder, "")
        self.assertIn("No-Comm stays on", done.call_args.args[2])
        app.processEvents()

    def test_vacuum_approval_needs_a_name_and_records_the_day(self):
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        panel = SettingsPanel()
        self.addCleanup(panel.deleteLater)
        panel.load_from_config(self.config)
        panel._vac_approved.setChecked(True)
        panel.save_to_config(self.config)
        self.assertIsNone(self.config.vacuum.output_only_approval())
        panel._vac_approved.setChecked(True)
        panel._vac_approver.setText("Bench owner")
        panel.save_to_config(self.config)
        self.assertEqual(self.config.vacuum.output_only_approval(),
                         {"approver": "Bench owner", "date": date.today().isoformat()})
