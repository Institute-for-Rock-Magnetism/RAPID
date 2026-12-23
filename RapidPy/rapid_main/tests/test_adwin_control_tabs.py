"""Offscreen checks for the ADwin tester's left-hand side tabs, using fakes only."""

import ctypes
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

if sys.platform == "win32":
    ctypes.windll.kernel32.SetErrorMode(0x8003)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from adwin_comms import app as comms
from tests.test_aux_adwin_safety import DiagnosticFixture

QtCore, QtGui, QtWidgets = comms.QtCore, comms.QtGui, comms.QtWidgets

# Each former left-hand card, the tab that now holds it, and controls that must live there.
EXPECTED_TABS = {
    "board": ("Board Configuration",
              ["_spin_board", "_edit_btl", "_btn_browse_btl", "_chk_force_reboot", "_btn_boot",
               "_btn_selftest", "_lbl_boot_status", "_btn_board_retry"]),
    "relays": ("Relay Test (Digital Outputs)", ["_btn_read_dig"]),
    "dac_adc": ("Direct DAC / ADC",
                ["_combo_drive_mode", "_spin_drive_limit", "_spin_dac_direct", "_spin_dac_v",
                 "_btn_write_dac", "_spin_adc_direct", "_btn_read_adc"]),
    "sine": ("Loopback Test",
             ["_spin_freq", "_spin_amp", "_spin_dur", "_spin_iorate", "_spin_dac_sig", "_spin_adc_sig",
              "_btn_run_sig", "_lbl_sig_status"]),
    "device_scan": ("Device # Diagnostics", ["_btn_diag_scan", "_btn_diag_apply", "_tbl_diag"]),
}

class ControlTabTests(DiagnosticFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        original_font = self.app.font()
        font_path = Path("C:/Windows/Fonts/segoeui.ttf")
        if font_path.exists():
            font_id = QtGui.QFontDatabase.addApplicationFont(str(font_path))
            self.addCleanup(QtGui.QFontDatabase.removeApplicationFont, font_id)
        self.app.setFont(QtGui.QFont("Segoe UI", 10))
        self.addCleanup(self.app.setFont, original_font)
        self.config_path = Path(self.directory.name) / "comms.json"
        for patcher in (
            patch.object(comms, "CONFIG_PATH", self.config_path),
            patch.object(comms.AdwinCommsApp, "_try_init_dll", autospec=True),
            patch.object(comms, "append_tester_log"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_window(self, *, booted=True):
        window = comms.AdwinCommsApp()
        window._ctrl = self.ctrl
        window._booted = booted
        window._update_hw_enabled()
        self.addCleanup(window.deleteLater)
        return window

    def page_titles(self, page):
        return {label.text() for label in page.findChildren(QtWidgets.QLabel)
                if label.objectName() == "cardTitle"}

    def test_every_former_panel_is_one_side_tab(self):
        window = self.make_window()
        keys = [key for key, *_ in window.CONTROL_TABS]
        self.assertEqual(keys, list(EXPECTED_TABS))
        self.assertEqual(window._control_nav.count(), len(keys))
        self.assertEqual(window._control_stack.count(), len(keys))
        panel = window._workspace.cards["controls"].body
        self.assertIs(panel.findChild(QtWidgets.QListWidget, "sideTabs"), window._control_nav)
        for row, key in enumerate(keys):
            with self.subTest(tab=key):
                title, controls = EXPECTED_TABS[key]
                page = window._control_pages[key]
                self.assertEqual(window._control_nav.item(row).data(QtCore.Qt.UserRole), key)
                self.assertEqual(self.page_titles(page), {title})
                for name in controls:
                    self.assertTrue(page.isAncestorOf(getattr(window, name)), name)
                window._control_nav.setCurrentRow(row)
                self.assertIs(window._control_stack.currentWidget(), page)
        relays = window._control_pages["relays"]
        for widget in [*window._relay_btns, *window._wiring_presets.values()]:
            self.assertTrue(relays.isAncestorOf(widget))
        self.assertEqual(len(window._relay_btns), 6)
        self.assertEqual(set(window._wiring_presets), {"axial", "transverse", "off"})
        setup = self.wiring_setup_button(window)
        self.assertTrue(relays.isAncestorOf(setup))
        self.assertIn(setup, window._booted_widgets)
        self.assertFalse(panel.isAncestorOf(window._btn_open_results))

    def wiring_setup_button(self, window):
        buttons = [b for b in window._control_pages["relays"].findChildren(QtWidgets.QPushButton)
                   if b.text() == "Relay Wiring Setup..."]
        self.assertEqual(len(buttons), 1)
        return buttons[0]

    def test_safety_controls_stay_outside_the_tabs_and_keep_their_wiring(self):
        names = ("_all_relays_off", "_stop_sig", "_boot_board", "_run_selftest", "_select_af_relay",
                 "_read_digout", "_write_dac", "_read_adc", "_run_sig", "_scan_device_numbers")
        mocks = {}
        for name in names:
            # Plain recording functions: PySide cannot safely connect signals to Mock objects.
            recorder = Mock()
            mocks[name] = recorder
            patcher = patch.object(comms.AdwinCommsApp, name,
                                   new=lambda self, *args, _rec=recorder: _rec(*args))
            patcher.start()
            self.addCleanup(patcher.stop)
        window = self.make_window()
        panel = window._workspace.cards["controls"].body
        for button in (window._btn_stop_sig, window._btn_recover_outputs, window._btn_wiring_setup_warning):
            self.assertFalse(panel.isAncestorOf(button))

        for key, *_ in window.CONTROL_TABS:
            # Buttons on hidden tabs still act through their original slots.
            window.show_control_tab(key)
            window._btn_recover_outputs.click()
            window._btn_stop_sig.setEnabled(True)
            window._btn_stop_sig.click()
        self.assertEqual(mocks["_all_relays_off"].call_count, len(window.CONTROL_TABS))
        self.assertEqual(mocks["_stop_sig"].call_count, len(window.CONTROL_TABS))

        window.show_control_tab("device_scan")
        clicks = {
            "_boot_board": window._btn_boot, "_run_selftest": window._btn_selftest,
            "_read_digout": window._btn_read_dig, "_write_dac": window._btn_write_dac,
            "_read_adc": window._btn_read_adc, "_run_sig": window._btn_run_sig,
            "_scan_device_numbers": window._btn_diag_scan,
        }
        for name, button in clicks.items():
            button.click()
            mocks[name].assert_called_once()
        window._wiring_presets["axial"].click()
        window._wiring_presets["off"].click()
        self.assertEqual([c.args for c in mocks["_select_af_relay"].call_args_list], [("axial",), ("off",)])
        window._btn_board_retry.click()
        self.assertEqual(mocks["_all_relays_off"].call_count, len(window.CONTROL_TABS) + 1)

    def test_enable_rules_still_reach_controls_on_every_tab(self):
        window = self.make_window(booted=False)
        for widget in window._booted_widgets:
            self.assertFalse(widget.isEnabled())
        self.assertFalse(window._btn_wiring_setup_warning.isEnabled())
        window._booted = True
        window._update_hw_enabled()
        for widget in window._booted_widgets:
            self.assertTrue(widget.isEnabled())
        self.assertTrue(window._btn_wiring_setup_warning.isEnabled())
        self.assertEqual(len(window._booted_widgets), 15)  # same set as before the side tabs
        window._ctrl = None
        window._update_hw_enabled()
        self.assertFalse(any(widget.isEnabled() for widget in window._booted_widgets))
        self.assertTrue(window._combo_drive_mode.isEnabled())

    def test_selected_tab_is_saved_and_restored(self):
        window = self.make_window()
        window.show_control_tab("sine")
        window._save_layout()
        saved = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["layout"]["tabs"]["controls"], "sine")
        reopened = self.make_window()
        self.assertIs(reopened._control_stack.currentWidget(), reopened._control_pages["sine"])

        saved["layout"]["tabs"]["controls"] = "removed"
        self.config_path.write_text(json.dumps(saved), encoding="utf-8")
        fallback = self.make_window()
        self.assertEqual(fallback._control_nav.currentRow(), 0)

    def test_each_tab_has_its_own_scrollable_page(self):
        window = self.make_window()
        window.show()
        self.addCleanup(window.hide)
        self.app.processEvents()
        for key, *_ in window.CONTROL_TABS:
            with self.subTest(tab=key):
                window.show_control_tab(key)
                self.app.processEvents()
                page = window._control_pages[key]
                self.assertTrue(page.isVisible())
                control = getattr(window, EXPECTED_TABS[key][1][-1])
                if key != "board":  # The Board retry button starts hidden.
                    page.ensureWidgetVisible(control)
                    self.assertTrue(page.viewport().rect().contains(
                        control.mapTo(page.viewport(), control.rect().center())))


if __name__ == "__main__":
    unittest.main()
