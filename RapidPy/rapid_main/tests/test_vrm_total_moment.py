"""Offscreen magnitude display tests using the sidebar's isolated simulated station."""
import csv
import math
from unittest.mock import patch

from PySide6 import QtWidgets
from rapidpy_common.plots import pg
from vrm_logger.models import MeasurementSample
from vrm_logger.designs.umn_soft import DARK_PALETTE, LIGHT_PALETTE

from test_vrm_history_sidebar import SidebarCase


HEADER = ("time_s,datetime_local,x_volts,y_volts,z_volts,x_baseline_v,y_baseline_v,"
          "z_baseline_v,x_display,y_display,z_display,display_unit")


class VrmTotalMomentTests(SidebarCase):
    def test_live_baseline_units_calibration_and_gaps(self):
        w = self.window()
        w.set_display_unit("Volts")
        w._baseline_raw = (10, 20, 30)
        w._handle_sample(MeasurementSample(0, 13, 16, 42))
        panel = w.plot_panel
        panel.total_btn.click()
        self.assertEqual(w.value_total.text(), "|M|: 13 V")
        self.assertEqual(list(panel.curve_total_sep.getData()[1]), [13])
        w.cal_x.setValue(-2)
        w.cal_y.setValue(3)
        w.cal_z.setValue(1)
        w.range_fact_spin.setValue(0.5)
        w.set_display_unit("Moment")
        self.assertEqual(w.value_total.text(), "|M|: 9 emu")
        self.assertEqual(list(panel.curve_total_overlay.getData()[1]), [9])
        w.cal_x.setValue(0)
        self.assertAlmostEqual(panel.curve_total_sep.getData()[1][0], math.sqrt(72))
        w.set_display_unit("Volts")
        self.assertEqual(w.value_total.text(), "|M|: 13 V")
        for t, missing in enumerate((math.nan, None), 1):
            w._handle_sample(MeasurementSample(t, 10, missing, 30))
            self.assertEqual(w.value_total.text(), "|M|: -- V")
        w._handle_sample(MeasurementSample(3, 10, 20, 30))
        for curve in (panel.curve_total_sep, panel.curve_total_overlay):
            times, values = curve.getData()
            self.assertEqual(list(times), [0, 1, 2, 3])
            self.assertTrue(all(math.isnan(v) for v in values[1:3]))
            self.assertEqual(values[-1], 0)
            self.assertEqual(curve.opts["connect"], "finite")

    def test_readouts_fit_with_sidebar_at_minimum_window_size(self):
        w = self.window()
        self.size_window(w, 960, 640)
        for enabled in (False, True, False):
            w.plot_panel.total_btn.setChecked(enabled)
            self.qt.processEvents()
            self.assertTrue(w.history_sidebar.isVisible())
            widgets = [w.value_x, w.value_y, w.value_z, w.plot_panel.total_btn,
                       w.plot_panel.mode_toggle_frame, w.unit_toggle_frame, *w.plot_panel.separate_plots]
            if enabled:
                widgets.append(w.value_total)
            for item in widgets:
                self.assertTrue(item.isVisible())
                self.assertTrue(w.rect().contains(item.mapTo(w, item.rect().bottomRight())),
                                (item.objectName(), item.geometry(), item.mapTo(w, item.rect().bottomRight())))

    def test_visibility_legend_hover_range_and_theme(self):
        w = self.window()
        w.set_display_unit("Volts")
        w._handle_sample(MeasurementSample(0, 3, 4, 12))
        w._handle_sample(MeasurementSample(1, 0, 0, 0))
        panel = w.plot_panel
        legend = w.plot.getPlotItem().legend
        self.assertFalse(panel.total_btn.isChecked())
        for mode in ("separate", "overlay"):
            panel.set_mode(mode)
            for enabled in (False, True, False):
                if enabled != panel.total_btn.isChecked():
                    panel.total_btn.click()
                self.qt.processEvents()
                self.assertEqual(w.value_total.isVisible(), enabled)
                self.assertEqual(panel.plot_total.isVisible(), enabled and mode == "separate")
                self.assertEqual(panel.curve_total_sep.isVisible(), enabled)
                self.assertEqual(panel.curve_total_overlay.isVisible(), enabled)
                self.assertEqual(len(panel.separate_plots), 4 if enabled else 3)
                self.assertEqual([label.text for _, label in legend.items].count("Total |M|"), int(enabled))
                self.assertEqual(panel.plot_z.getAxis("bottom").isVisible(), not enabled)
                plot = w.plot if mode == "overlay" else panel.separate_plots[-1]
                pos = plot.getViewBox().mapViewToScene(pg.Point(0, 6))
                with patch.object(QtWidgets.QToolTip, "showText") as tip:
                    if mode == "overlay":
                        w._on_mouse_moved((pos,))
                    else:
                        panel._on_mouse_moved(plot, (pos,))
                    tip.assert_called_once()
                    self.assertEqual("|M|: 13 V" in tip.call_args.args[1], enabled)
                if enabled:
                    self.assertIs(panel.plot_total.getViewBox().linkedView(pg.ViewBox.XAxis),
                                  panel.plot_x.getViewBox())
                    self.assertGreater(plot.getViewBox().viewRange()[1][1], 13)
                    self.assertLess(panel.plot_x.getViewBox().viewRange()[1][1], 4)
                    for palette in (DARK_PALETTE, LIGHT_PALETTE):
                        w.apply_umn_theme(palette.theme)
                        for curve in (panel.curve_total_sep, panel.curve_total_overlay):
                            self.assertEqual(curve.opts["pen"].color().name(), palette.trace_total.lower())
                            self.assertNotIn(palette.trace_total, palette.trace_colors)

    def test_total_respects_manual_zoom_and_missing_channel(self):
        w = self.window()
        panel = w.plot_panel
        panel.set_data([0, 1], [3, 4], [4, 5], [12])
        panel.plot_x.setYRange(2, 5, padding=0)
        panel.total_btn.click()
        self.assertTrue(panel.auto_range_paused)
        self.assertEqual(panel.plot_x.getViewBox().viewRange()[1], [2, 5])
        self.assertGreater(panel.plot_total.getViewBox().viewRange()[1][1], 13)
        self.assertTrue(math.isnan(panel.curve_total_sep.getData()[1][1]))
        panel.auto_btn.click()
        self.assertTrue(panel.auto_range_enabled)
        panel.plot_total.setYRange(1, 2, padding=0)
        self.assertTrue(panel.auto_range_paused)
        panel.clear()
        self.assertTrue(panel.auto_range_enabled)
        self.assertIsNone(panel.curve_total_overlay.getData()[1])

    def test_history_stored_display_columns_shared_toggle_and_relaunch(self):
        path = self.current / "mixed.csv"
        path.write_text(HEADER + "\n"
                        "0,2026-01-01 09:00:00,2,3,4,1,1,1,3,4,12,Moment\n"
                        "1,2026-01-01 09:00:01,2,3,4,1,1,1,1,2,3,Volts\n"
                        "2,2026-01-01 09:00:02,2,nan,4,1,1,1,1,,3,Moment\n")
        w = self.window(persist=True)
        w.set_display_unit("Moment")
        w.cal_x.setValue(2)
        w.cal_y.setValue(-3)
        w.cal_z.setValue(4)
        w.range_fact_spin.setValue(0.5)
        view = w.history_view
        self.wait(lambda: len(view.sessions) == 1)
        w.history_sidebar.list.itemClicked.emit(w.history_sidebar.list.item(1))
        self.wait(lambda: view.selected_report is not None)
        panel = view.plot_panel
        self.assertTrue(panel.total_btn.isVisible())
        self.assertFalse(panel.total_btn.isChecked())
        panel.total_btn.click()
        self.assertTrue(w.plot_panel.total_btn.isChecked())
        values = panel.curve_total_sep.getData()[1]
        self.assertEqual(values[0], 13)
        self.assertAlmostEqual(values[1], math.sqrt(46))
        self.assertTrue(math.isnan(values[2]))
        self.assertEqual(view.selected_report.axes[1].mean_v, 3)
        panel.overlay_btn.click()
        self.qt.processEvents()
        pos = view.plot.getViewBox().mapViewToScene(pg.Point(0, 13))
        with patch.object(QtWidgets.QToolTip, "showText") as tip:
            panel._on_mouse_moved(view.plot, (pos,))
            tip.assert_called_once()
            self.assertIn("|M|: 13 emu", tip.call_args.args[1])
        view.set_display_unit("Volts")
        self.assertAlmostEqual(panel.curve_total_overlay.getData()[1][1], math.sqrt(14))
        self.assertTrue(math.isnan(panel.curve_total_overlay.getData()[1][2]))
        w.close()
        reopened = self.window(persist=True)
        self.assertTrue(reopened.plot_panel.total_btn.isChecked())
        self.assertTrue(reopened.history_view.plot_panel.total_btn.isChecked())
        reopened.plot_panel.total_btn.click()
        self.assertFalse(reopened.history_view.plot_panel.total_btn.isChecked())
        reopened.close()
        self.assertFalse(self.window(persist=True).plot_panel.total_btn.isChecked())

    def test_simulated_logging_continues_in_same_csv(self):
        w = self.window()
        w.interval_spin.setValue(0.05)
        w.baseline_btn.click()
        w.start_btn.click()
        self.wait(lambda: len(w._time) >= 2)
        thread, worker, handle = w._thread, w._worker, w._csv_handle
        baseline, epoch = w._baseline_raw, w._session_start_epoch
        path = w._session_record["output_path"]
        for enabled in (True, False, True):
            count = w._session_record["row_count"]
            w.plot_panel.total_btn.click()
            self.assertEqual(w.value_total.isVisible(), enabled)
            self.wait(lambda: w._session_record["row_count"] > count)
            self.assertIs(w._thread, thread)
            self.assertTrue(thread.isRunning())
            self.assertIs(w._worker, worker)
            self.assertEqual(worker._interval_s, 0.05)
            self.assertEqual(w._session_start_epoch, epoch)
            self.assertEqual(w._baseline_raw, baseline)
            self.assertIs(w._csv_handle, handle)
            with path.open(newline="") as stream:
                header, *rows = csv.reader(stream)
            self.assertEqual(header, HEADER.split(","))
            self.assertEqual(len(rows), w._session_record["row_count"])
            self.assertTrue(all(len(row) == len(header) for row in rows))
        w.stop_btn.click()
        self.wait(lambda: w._thread is None)
