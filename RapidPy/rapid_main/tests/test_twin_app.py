"""The composed twin observes accepted app transitions and never owns a device."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtWidgets

from rapid_main.app import MainWindow
from rapid_main.offline_profile import offline_profile
from rapid_main.queue_compiler import QueueCommand, QueueOptions
from rapid_main.twin.model import Mode, Source, ValueKind, WorkflowReading


class TwinAppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(offline_profile(Path(directory)))
        self.window = MainWindow()
        self.addCleanup(self.dispose)

    def dispose(self):
        self.window._queue_active = False
        self.window._shutdown_cleanup_requested = True
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_card_page_and_startup_feed_share_passive_reader(self):
        window = self.window
        panel = window._instrument_panel
        self.assertIs(panel.presenter.reader, window._twin_reader)
        self.assertIs(window._measurement_backend._twin_feed, window._twin_feeds[Source.SIMULATOR])
        page = panel.open_twin_page()
        self.assertIs(panel.open_twin_page(), page)
        self.assertIsNotNone(panel.baseline_action())
        window.set_sample("Fixture A")
        window.set_step("NRM")
        window.set_flow_state("measuring")
        workflow = window._twin_reader.snapshot().workflow
        self.assertEqual((workflow.sample_id, workflow.label, workflow.phase), ("Fixture A", "NRM", "measuring"))
        self.assertFalse(workflow.confirmed)
        self.assertFalse(window._ownership.is_owned("measurement"))
        window._observe_idle_squid()
        self.assertIsNotNone(window._twin_reader.snapshot().squid.moment_emu)

    def test_measuring_page_opens_at_start_and_cannot_stop_the_run(self):
        window = self.window
        window.navigate_to("queue")
        with patch.object(window, "navigate_to", wraps=window.navigate_to) as opened:
            window._show_measuring_page()
            opened.assert_called_once_with("measure")
        with (patch.object(window._measurement, "begin_queue_run", side_effect=RuntimeError("paint")),
              self.assertLogs("rapid_main.app", "ERROR")):
            window._show_measuring_page()

    def test_standalone_admission_binds_before_start_and_freezes_geometry(self):
        window = self.window
        read = window._twin_reader.snapshot
        original = read()
        lease = window.acquire_measurement_device("measurement_panel")
        self.addCleanup(lease.release)
        active = read()
        self.assertGreater(active.epoch, original.epoch)
        self.assertEqual(active.geometry, original.geometry)
        feed = window._measurement_backend._twin_feed
        window.config.twin_display.profile_id = "Accepted display profile"
        self.assertEqual(read().geometry, original.geometry)
        window.start_run(["NRM"])
        self.assertEqual(read().epoch, active.epoch)
        lease.release()
        window.stop_run()
        self.assertFalse(feed.available)
        self.assertEqual(read().geometry.mechanical.profile_id, "Accepted display profile")
        self.assertGreater(read().geometry.revision, active.geometry.revision)

        thermal = window.acquire_devices(("measurement", "changer"), "measurement_panel")
        try:
            self.assertEqual(window._measurement_backend._twin_feed.epoch, read().epoch)
        finally:
            thermal.release()
            window.stop_run()

    def test_fallback_queue_and_embedded_measurement_share_epoch(self):
        window = self.window
        previous = window._twin_reader.snapshot().epoch
        command = QueueCommand("Meas", 47, "site", "Specimen A")
        prepared = SimpleNamespace(samples=[], options=None, commands=[command], source_indexes={})
        with (
            patch.object(window, "_prepare_legacy_up_sources", return_value=True),
            patch.object(window, "_missing_required_queue_methods", return_value=[]),
            patch.object(window, "_run_next_queue_command"),
        ):
            self.assertTrue(window._admit_prepared_queue(prepared))
        self.assertGreater(window._twin_reader.snapshot().epoch, previous)
        feed = window._measurement_backend._twin_feed
        window._queue_current_command = command
        window.set_flow_state("loading")
        self.assertEqual(window._twin_reader.snapshot().workflow.cup, 47)
        lease = window.acquire_measurement_device("queue_workflow")
        try:
            self.assertEqual(window._twin_reader.snapshot().epoch, feed.epoch)
        finally:
            lease.release()
        window._finalize_queue_run("complete", return_to_safe=False)
        self.assertEqual(window._twin_reader.snapshot().epoch, feed.epoch)
        self.assertEqual(window._twin_reader.snapshot().workflow.phase, "complete")
        self.assertFalse(feed.available)
        self.assertFalse(feed.emit("late", lambda stamp: WorkflowReading(stamp, phase="error"),
                                   kind=ValueKind.OBSERVED))

    def test_mode_rebuild_rejects_old_simulation_observations(self):
        window = self.window
        feed = window._twin_feeds[Source.SIMULATOR]
        with (
            patch("rapid_main.app.build_backend_or_unavailable", return_value=None),
            patch("rapid_main.app.build_measurement_backend", return_value=object()),
            patch.object(window, "_refresh_dashboard_diagnostics"),
        ):
            window._on_nocomm_toggled(False)
        snapshot = window._twin_reader.snapshot()
        self.assertEqual(snapshot.mode, Mode.LIVE)
        self.assertGreater(snapshot.epoch, feed.epoch)
        self.assertFalse(feed.emit("late", lambda stamp: WorkflowReading(stamp, phase="measuring"),
                                   kind=ValueKind.OBSERVED))
        self.assertIsNone(snapshot.squid)

    def test_start_asks_once_then_homes_centers_and_measures(self):
        window = self.window
        window.config.motor_station.use_xy_table = True
        station = SimpleNamespace(use_xy_table=True, nearest_empty=lambda _hole: 46)
        title, text = window._native_start_question(station, [SimpleNamespace(hole=1, do_up=True)])
        self.assertEqual(title, "Start changer")
        for part in ("center the table and start measuring", "arrows up", "cup 46 is empty", "glass tube is empty"):
            self.assertIn(part, text)
        window._queue_native_session = object()
        window._queue_command_worker = SimpleNamespace(ok=True, error="")
        window._queue_worker_command = QueueCommand("NativeStartup")
        original, backend = window._measurement_backend, Mock()
        window._measurement_backend = backend
        try:
            with (patch.object(window, "_start_queue_command_worker") as start,
                  patch.object(QtWidgets.QMessageBox, "question", side_effect=AssertionError("asked again"))):
                window._queue_command_settled()
                command, action = start.call_args.args[:2]
                self.assertEqual(command.command_type, "NativeTrayReady")
                action()
                backend.record_queue_tray_confirmation.assert_called_once()
                backend.park_queue_station.assert_not_called()
                window._queue_command_worker = SimpleNamespace(ok=True, error="")
                window._queue_worker_command = command
                with patch.object(window, "_save_queue_state"), patch.object(window._queue_advance_timer, "start") as advance:
                    window._queue_command_settled()
                advance.assert_called_once_with(0)
        finally:
            window._queue_native_session = None
            window._measurement_backend = original

    def test_native_queue_binds_epoch_before_startup_worker(self):
        window = self.window
        window.config.general.nocomm = False
        window.config.motor_station.use_xy_table = True
        window._publish_autocal_snapshot()
        previous = window._twin_reader.snapshot().epoch
        startup = SimpleNamespace(session=object())
        backend = Mock()
        backend._safety_store.pending.return_value = None
        backend.prepare_queue_lifetime.return_value = startup
        window._measurement_backend = backend
        station = SimpleNamespace(use_xy_table=True)

        def starting(command, action, leases, **options):
            self.assertEqual(command.command_type, "NativeStartup")
            self.assertIs(action, backend.start_queue_lifetime)
            self.assertEqual(window._twin_reader.snapshot().mode, Mode.LIVE)
            self.assertGreater(window.measurement_twin_feed().epoch, previous)

        with (
            patch.object(window, "_missing_required_queue_methods", return_value=[]),
            patch.object(window, "_prepare_legacy_up_sources", return_value=True),
            patch.object(window, "_legacy_up_plan", return_value={}),
            patch.object(window, "_start_queue_command_worker", side_effect=starting) as worker,
            patch("rapid_main.queue_station.QueueStationGeometry.from_config", return_value=station),
            patch.object(QtWidgets.QMessageBox, "question", return_value=QtWidgets.QMessageBox.StandardButton.Yes),
            patch.object(QtWidgets.QMessageBox, "critical", side_effect=AssertionError("Native startup refused")),
        ):
            window._queue_source_indexes = {}
            try:
                self.assertTrue(window._start_native_queue([], QueueOptions(use_xy_table=True)))
                worker.assert_called_once()
            finally:
                window._queue_native_session = window._queue_native_startup = None
                window._release_queue_lease()
