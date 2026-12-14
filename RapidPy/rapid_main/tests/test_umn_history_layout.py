"""UMN Soft sidebar layout and theme regressions."""
from test_vrm_history_sidebar import SidebarCase
from vrm_logger import dock_utils
from vrm_logger.designs import resolve_design


class UmnHistoryLayoutTests(SidebarCase):
    def test_default_and_explicit_designs(self):
        self.assertEqual(resolve_design(env={}).slug, "umn_soft")
        self.assertIsNone(resolve_design("legacy"))
        for number in range(1, 6):
            self.assertEqual(resolve_design(number).number, number)
            window = self.window(design=number)
            self.assertIsNone(window.history_view)
            self.assertFalse(hasattr(window, "history_sidebar"))
            window.close()

    def test_collapsed_width_persists_with_temp_settings(self):
        w = self.window(persist=True)
        self.size_window(w, 1500, 840)
        self.qt.processEvents()
        w.history_splitter.moveSplitter(320, 1)
        self.qt.processEvents()
        width = w.history_sidebar.width()
        self.assertEqual(width, 320)
        w.sidebar_toggle.click()
        self.qt.processEvents()
        self.assertTrue(w.history_sidebar.isHidden())
        w.close()
        self.assertEqual(self.settings().value(dock_utils.LAYOUT_SIDEBAR_WIDTH, type=int), width)
        reopened = self.window(persist=True)
        self.assertFalse(reopened.sidebar_toggle.isChecked())
        self.assertTrue(reopened.history_sidebar.isHidden())
        self.size_window(reopened, 1500, 840)
        reopened.sidebar_toggle.click()
        self.qt.processEvents()
        self.assertEqual(reopened.history_sidebar.width(), width)
        reopened.close()
        self.assertTrue(self.settings().value(dock_utils.LAYOUT_SIDEBAR_OPEN, type=bool))
        expanded = self.window(persist=True)
        self.size_window(expanded, 1500, 840)
        self.qt.processEvents()
        self.assertTrue(expanded.history_sidebar.isVisible())
        self.assertEqual(expanded.history_sidebar.width(), width)

    def test_simulation_remembers_its_own_folders(self):
        w = self.window(persist=True)
        other = self.root / "practice"
        w.file_edit.setText(str(other / "trial.csv"))
        w.interval_spin.setValue(0.05)
        w.baseline_btn.click()
        w.start_btn.click()
        self.wait(lambda: len(w._time) > 0)
        w.stop_btn.click()
        self.wait(lambda: w._thread is None)
        w.close()
        reopened = self.window(persist=True)
        self.wait(lambda: len(reopened.history_view.sessions) == 1)
        self.assertEqual(reopened.history_view.sessions[0].path.name, "trial.csv")
        self.assertEqual(reopened._config.history_dirs, [str(other)])

    def test_live_theme_switch_and_disabled_persistence(self):
        self.session(self.current / "gold.csv")
        self.session(self.current / "Early_field_measurement_003_long_file_name.csv", days=1)
        w = self.window()
        self.wait(lambda: w.history_sidebar.list.count() == 4)
        self.size_window(w, 1320, 840)
        for theme in ("dark", "light"):
            w.apply_umn_theme(theme)
            self.qt.processEvents()
            self.assertEqual(w.history_sidebar.colors.theme, theme)
            self.assertEqual(w.history_view.current_theme, theme)
            self.assertIsNone(w.plot.graphicsEffect())
            self.assertFalse(w.history_sidebar.grab().isNull())
        self.size_window(w, 960, 640)
        self.qt.processEvents()
        self.assertTrue(w.rect().contains(w.value_z.mapTo(w, w.value_z.rect().bottomRight())))
        w.sidebar_toggle.click()
        w.close()
        self.assertFalse(self.settings().contains(dock_utils.LAYOUT_SIDEBAR_OPEN))
