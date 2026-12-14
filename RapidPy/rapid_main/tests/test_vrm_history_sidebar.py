"""Offscreen Live/History integration with isolated settings and no serial access."""
from datetime import date, datetime, time, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic, sleep
import unittest
from unittest.mock import Mock, patch
import warnings

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import isValid

from vrm_logger import app, config, dock_utils, history
from vrm_logger.session_manifest import write_vrm_output_manifest


class SidebarCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        # The Windows offscreen plugin can start without any fonts.
        if not QtGui.QFontDatabase.families():
            for font in ("segoeui", "segoeuib"):
                QtGui.QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{font}.ttf")

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.current = self.root / "current"
        self.current.mkdir()
        self.enterContext(patch.dict(os.environ, RAPID_CONFIG=str(self.root / "station.json")))
        self.enterContext(patch.object(config, "CONFIG_FILE", self.root / "vrm.json"))
        self.enterContext(patch.object(dock_utils, "make_layout_settings", self.settings))
        self.enterContext(patch.object(app, "load_handoff_context", return_value={
            "association_status": "standalone", "intended_output_dir": str(self.current),
        }))
        self.enterContext(patch.object(app, "_auto_find_ini", return_value=None))
        self.enterContext(patch.object(app.MainWindow, "_find_squid", lambda window: None))
        client = app.SimulatedSquidClient()
        client.disconnect = Mock()
        self.enterContext(patch.object(app, "SquidSerialClient", return_value=client))
        self.enterContext(patch.object(app.list_ports, "comports", return_value=[]))
        serial = self.enterContext(patch("serial.Serial", side_effect=AssertionError("No serial access")))
        self.addCleanup(serial.assert_not_called)

    def settings(self):
        return QtCore.QSettings(str(self.root / "workspace.ini"), QtCore.QSettings.IniFormat)

    def wait(self, predicate):
        end = monotonic() + 5
        while not predicate() and monotonic() < end:
            self.qt.processEvents()
            sleep(0.005)
        self.assertTrue(predicate())

    def window(self, simulated=True, persist=False, design=6):
        # PySide warns per curve when pyqtgraph reparents new items into a ViewBox.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", "Failed to disconnect", RuntimeWarning,
                                    r"pyqtgraph\.graphicsItems\.GraphicsItem$")
            window = app.MainWindow(design=design, force_simulated=simulated, persist_layout=persist)

        def cleanup():
            if not isValid(window):
                return
            if not window._closing:
                window.close()
            self.wait(lambda: window._thread is None)
            self.dispose(window)

        self.addCleanup(cleanup)
        window.show()
        self.qt.processEvents()
        return window

    def size_window(self, window, width, height):
        # The offscreen screen is only 800 px wide. Earlier tests in a full run
        # can leave Qt clamping windows to it, so pin the size under test.
        window.setMinimumSize(width, height)
        window.resize(width, height)
        self.qt.processEvents()

    def dispose(self, window):
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.DeferredDelete)

    def session(self, path, days=0, hour=9, append=False):
        when = datetime.combine(date.today() - timedelta(days=days), time(hour))
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a" if append else "w") as handle:
            if not append:
                handle.write("time_s,datetime_local,x_volts,y_volts,z_volts,x_baseline_v,y_baseline_v,"
                             "z_baseline_v,x_display,y_display,z_display,display_unit\n")
            handle.write(f"0,{when.isoformat()},1,2,3,0,0,0,1,2,3,Volts\n")
        write_vrm_output_manifest(
            path, session_id=f"{path.stem}-{hour}", session_start_epoch=when.timestamp(),
            session_end_epoch=when.timestamp() + 65, row_count=1, outcome="operator_stopped",
            write_mode="append" if append else "new", interval_s=1, spacing_mode="Linear",
            display_unit="Volts", baseline_volts=(0, 0, 0), calibration={}, provenance="live_hardware",
        )


class VrmHistorySidebarTests(SidebarCase):
    def test_folders_grouping_sort_filter_refresh_and_simulated_exclusion(self):
        a, b = self.root / "a", self.root / "b"
        self.session(a / "old.csv", days=4)
        self.session(b / "recent.csv", days=1)
        self.session(a / "early.csv")
        self.session(self.current / "latest.csv", hour=14)
        self.session(self.current / "SIMULATED" / "practice.csv")
        self.session(self.current / "nested" / "middle.csv", hour=11)
        config.save_config(config.AppConfig(output_dir=str(self.current), history_dirs=[
            str(a), str(self.root / "missing"), str(b), str(self.current / "nested"),
        ]))
        w = self.window(simulated=False)
        sidebar = w.history_sidebar
        self.wait(lambda: sidebar.list.count() == 8)

        def labels():
            result = []
            for i in range(sidebar.list.count()):
                item = sidebar.list.item(i)
                summary = item.data(QtCore.Qt.UserRole)
                result.append(summary.path.name if summary else item.text())
            return result

        old = str(date.today() - timedelta(days=4))
        self.assertEqual(labels(), ["Today", "latest.csv", "middle.csv", "early.csv",
                                    "Yesterday", "recent.csv", old, "old.csv"])
        self.assertIn("1m 05s", sidebar.list.item(1).text())
        sidebar.filter_edit.setText("EARly")
        self.assertEqual(labels(), ["Today", "early.csv"])
        sidebar.filter_edit.setText(old)
        self.assertEqual(labels(), [old, "old.csv"])
        sidebar.filter_edit.setText("yesterday")
        self.assertEqual(labels(), ["Yesterday", "recent.csv"])
        sidebar.filter_edit.clear()
        (b / "broken.csv").write_text("not a VRM CSV")
        sidebar.refresh_btn.click()
        self.wait(lambda: "broken.csv" in labels())
        self.assertIn("Unreadable", sidebar.list.item(labels().index("broken.csv")).text())

    def test_finalized_folder_survives_a_change_to_the_csv_field_and_relaunch(self):
        config.save_config(config.AppConfig(output_dir=str(self.current)))
        w = self.window(simulated=False)
        w.interval_spin.setValue(0.05)
        w.baseline_btn.click()
        w.start_btn.click()
        self.wait(lambda: len(w._time) > 0)
        path = w._session_record["output_path"]
        w.history_sidebar.list.itemClicked.emit(w.history_sidebar.list.item(1))
        self.assertEqual(w.history_view.selected_summary.status, "recording")
        w.file_edit.setText(str(self.root / "next" / "future.csv"))
        w.stop_btn.click()
        self.wait(lambda: w._thread is None)
        self.assertEqual(config.load_config().history_dirs, [str(self.current)])
        self.wait(lambda: w.history_view.selected_report is not None)
        self.assertEqual(w.history_view.selected_summary.status, "operator_stopped")
        w.close()
        reopened = self.window(simulated=False)
        self.wait(lambda: len(reopened.history_view.sessions) == 1)
        self.assertEqual(reopened.history_view.sessions[0].path, path)

    def test_open_folder_does_not_switch_workspaces(self):
        self.session(self.current / "old.csv")
        w = self.window()
        sidebar = w.history_sidebar
        self.wait(lambda: sidebar.list.count() == 2)
        pos = sidebar.list.visualItemRect(sidebar.list.item(1)).center()
        with patch.object(QtGui, "QDesktopServices") as desktop:
            sidebar.list.customContextMenuRequested.emit(pos)
            menu = sidebar.findChild(QtWidgets.QMenu)
            self.assertEqual(menu.actions()[0].text(), "Open folder")
            menu.actions()[0].trigger()
            menu.close()
        desktop.openUrl.assert_called_once_with(QtCore.QUrl.fromLocalFile(str(self.current)))
        self.assertEqual(w.active_view, "live")

    def test_recording_and_selecting_an_appended_session(self):
        path = self.current / "shared.csv"
        self.session(path, days=1)
        self.session(path, days=1, hour=10, append=True)
        w = self.window()
        sidebar = w.history_sidebar
        self.wait(lambda: len(w.history_view.sessions) == 2)
        w.interval_spin.setValue(0.05)
        w.baseline_btn.click()
        w.start_btn.click()
        self.wait(lambda: len(w._time) >= 2)
        thread = w._thread
        self.size_window(w, 960, 640)
        self.qt.processEvents()
        for label in (w.value_x, w.value_y, w.value_z):
            self.assertTrue(label.isVisibleTo(w))
            self.assertTrue(w.rect().contains(label.mapTo(w, label.rect().bottomRight())))
        self.size_window(w, 1320, 840)
        sidebar.refresh_btn.click()
        self.wait(lambda: not sidebar._scanning)
        self.assertEqual(len(w.history_view.sessions), 3)
        self.assertIn("Recording", sidebar.list.item(1).text())
        self.assertGreater(w.history_view.sessions[0].row_count, 0)
        w.sidebar_toggle.click()
        self.qt.processEvents()
        self.assertTrue(sidebar.isHidden())
        w.sidebar_toggle.click()
        self.qt.processEvents()
        item = sidebar.list.item(4)
        QtTest.QTest.mouseClick(sidebar.list.viewport(), QtCore.Qt.LeftButton,
                                pos=sidebar.list.visualItemRect(item).center())
        self.assertEqual(w.active_view, "history")
        self.assertEqual(w.history_view.selected_summary.session_id, "shared-9")
        self.wait(lambda: w.history_view.selected_report is not None)
        count = len(w._time)
        self.wait(lambda: len(w._time) > count)
        self.assertIs(w._thread, thread)
        self.assertTrue(thread.isRunning())
        w.view_toggle_live_btn.click()
        w.file_edit.setText(str(self.root / "other" / "new.csv"))
        w.stop_btn.click()
        self.wait(lambda: w._thread is None)
        self.wait(lambda: len(w.history_view.sessions) == 3 and
                  w.history_view.sessions[0].status == "operator_stopped")
        self.assertEqual(w._config.history_dirs, [str(self.current)])
        self.assertFalse(config.CONFIG_FILE.exists())

    def test_slow_scan_ignores_obsolete_result_on_folder_change(self):
        started, release = Event(), Event()
        threads = []
        self.session(self.current / "stale.csv")
        newer = self.root / "new"
        self.session(newer / "good.csv")
        scan = history.scan_sessions

        def gated(folder, **kwargs):
            threads.append(get_ident())
            if folder == self.current:
                started.set()
                release.wait(4)
            return scan(folder, **kwargs)

        self.enterContext(patch.object(history, "scan_sessions", gated))
        self.addCleanup(release.set)
        w = self.window()
        self.assertTrue(started.wait(1))
        self.assertNotIn(get_ident(), threads)
        seen = []
        w.history_view.sessions_changed.connect(lambda rows: seen.extend(s.path.name for s in rows))
        w.file_edit.setText(str(newer / "run.csv"))
        self.wait(lambda: not w._history_timer.isActive())
        release.set()
        self.wait(lambda: bool(seen))
        self.assertEqual(seen, ["good.csv"])

    def test_close_during_scan(self):
        started, release, done = Event(), Event(), Event()

        def gated(*args, **kwargs):
            started.set()
            release.wait(5)
            done.set()
            return []

        self.enterContext(patch.object(history, "scan_sessions", gated))
        self.addCleanup(release.set)
        w = self.window()
        self.assertTrue(started.wait(1))
        delivered = []
        w.history_view.sessions_changed.connect(delivered.append)
        self.assertTrue(w.close())
        self.assertFalse(done.is_set())
        self.dispose(w)
        self.assertFalse(isValid(w))
        release.set()
        self.wait(done.is_set)
        self.qt.processEvents()
        self.assertEqual(delivered, [])

    def test_recent_folders_are_resolved_deduplicated_capped_and_persisted(self):
        cfg = config.AppConfig()
        for i in range(24):
            folder = self.root / str(i)
            folder.mkdir()
            cfg.remember_history_dir(folder)
        cfg.remember_history_dir(self.current / ".." / "12")
        config.save_config(cfg)
        paths = config.load_config().history_dirs
        self.assertEqual(len(paths), 20)
        self.assertEqual(len(set(paths)), 20)
        self.assertEqual(paths[:2], [str(self.root / "12"), str(self.root / "23")])
        self.assertEqual(paths[-1], str(self.root / "4"))

    def test_sidebar_collapses_from_its_header_the_divider_and_ctrl_b_and_reopens_from_the_rail(self):
        w = self.window(persist=True)
        sidebar, rail, splitter = w.history_sidebar, w.history_sidebar_rail, w.history_splitter
        self.assertTrue(sidebar.isVisible())
        self.assertFalse(rail.isVisible())

        sidebar.collapse_btn.click()
        self.qt.processEvents()
        self.assertTrue(sidebar.isHidden())
        self.assertTrue(rail.isVisible())
        self.assertFalse(w.sidebar_toggle.isChecked())

        rail.click()
        self.qt.processEvents()
        self.assertTrue(sidebar.isVisible())
        self.assertFalse(rail.isVisible())
        self.assertGreater(splitter.sizes()[0], 0)

        width = sidebar.preferred_width
        splitter.setSizes([0, 1000])
        splitter.splitterMoved.emit(0, 1)
        self.qt.processEvents()
        self.assertTrue(sidebar.isHidden())
        self.assertTrue(rail.isVisible())
        self.assertEqual(sidebar.preferred_width, width)

        w.sidebar_shortcut.activated.emit()
        self.qt.processEvents()
        self.assertTrue(sidebar.isVisible())
        self.assertGreaterEqual(splitter.sizes()[0], sidebar.minimumWidth())
        self.assertEqual(sidebar.preferred_width, width)

        w.sidebar_shortcut.activated.emit()
        w.close()
        self.assertFalse(self.settings().value(dock_utils.LAYOUT_SIDEBAR_OPEN, type=bool))
        reopened = self.window(persist=True)
        self.assertTrue(reopened.history_sidebar.isHidden())
        self.assertTrue(reopened.history_sidebar_rail.isVisible())
