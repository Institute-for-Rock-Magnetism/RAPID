from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from rapid_main.data_model import MeasurementStep, SpecimenMeta
from rapid_main.io.specimen_writer import write_header
from rapid_main.specimen_metadata import capture_specimen_metadata, restore_specimen_metadata
from tests.test_queue_pair import InjectedStation
from rapid_main.dialogs.plots import PlotsDialog
from rapid_main.hardware_contracts import NoCommBackend
from rapid_main.measurement_worker import StepResult
from rapid_main.measurement_worker import MeasurementWorker
from rapid_main.config import AppConfig
from rapid_main.io.sample_index import read_sample_index_registrations
from rapid_main.data_model import SampleIndexRegistration, SampleIndexRegistrations
from rapid_main.panels.measurement import _resolve_measurement_backend
from rapid_main.panels.measurement import MeasurementPanel


class _WindowWithBackend:
    def __init__(self, backend: object) -> None:
        self._backend = backend

    def measurement_backend(self) -> object:
        return self._backend


class _WindowWithoutBackend:
    pass


class _WindowWithBadBackend:
    def measurement_backend(self) -> object:
        return object()


class _WindowWithNonCallableBackendAttr:
    measurement_backend = NoCommBackend()


class TestMeasurementPanelHelpers(unittest.TestCase):
    @staticmethod
    def _dispose_window(window):
        window.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        QtWidgets.QApplication.instance().processEvents()

    def test_invalid_specimen_paths_do_not_acquire_ownership_or_construct_workers(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(self._dispose_window, window)
        panel = MeasurementPanel(window)
        window._sequence_labels = ['NRM']
        window.measurement_backend = lambda: NoCommBackend()
        acquired, warnings = [], []
        panel._acquire_ownerships = lambda *args, **kwargs: acquired.append(True)
        with tempfile.TemporaryDirectory() as directory:
            window.config = AppConfig()
            window.config.general.data_dir = str(Path(directory) / 'output')
            with patch.object(QtWidgets.QMessageBox, 'warning', lambda *args: warnings.append(args[-1])):
                for name in ('../outside', 'C:outside', 'NUL', 'provenance.json'):
                    self.assertFalse(panel.start_measurement_for_sample(name))
            self.assertFalse((Path(directory) / 'output').exists())
        self.assertEqual(acquired, [])
        self.assertEqual(len(warnings), 4)
        self.assertIsNone(panel._worker)

    def test_queue_uses_original_index_metadata_and_separate_outputs_for_duplicate_names(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(self._dispose_window, window)
        panel = MeasurementPanel(window)
        window._sequence_labels = ['IRM100']
        window.queue_measurement_labels = lambda name: ['NRM']
        window.measurement_backend = lambda: NoCommBackend()
        window.set_status = lambda message: None
        window.sample_registrations = SampleIndexRegistrations([SampleIndexRegistration('SAME', formation='WrongUnit', location='WrongSite')])
        folders = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            window.config = AppConfig()
            window.config.general.data_dir = str(root / 'output')
            window.config.general.sample_dir = str(root / 'wrong')
            for folder, unit in (('one', 'OriginalUnit'), ('two', 'OtherUnit')):
                index = root / folder / 'index.sam'
                index.parent.mkdir()
                index.write_text('SAME 2 ' + unit + ' Site\n', encoding='latin-1')
                registrations = read_sample_index_registrations(index)
                write_header(index.parent / 'SAME', SpecimenMeta('SAME', comment='Header', volume=8.2, core_plate_strike=123))
                snapshot = capture_specimen_metadata('SAME', sample_dir=index.parent, registrations=registrations)
                window.queue_measurement_source = lambda name, index=index, registrations=registrations: (index, registrations)
                window.queue_measurement_metadata = lambda name, snapshot=snapshot: restore_specimen_metadata(snapshot)
                provenance = dict(schema='rapidpy.queue_specimen_source.v1', source_file=str(index),
                    file_id=str(index), index_sha256='a' * 64, row_id='b' * 32, specimen=snapshot)
                window.queue_measurement_provenance = lambda name, provenance=provenance: provenance
                with patch.object(MeasurementWorker, 'start', lambda worker: None):
                    self.assertTrue(panel.start_measurement_for_sample('SAME', queue_run=True))
                self.assertEqual(panel._worker._meta.site, unit)
                self.assertEqual(panel._worker._meta.location, 'Site')
                self.assertEqual((panel._worker._meta.volume, panel._worker._meta.core_plate_strike), (8.2, 123))
                self.assertEqual(panel._worker._base_provenance()['specimen_source'], provenance)
                folders.append(panel._worker._output_dir)
                worker = panel._worker
                self.assertIsNone(worker._sample_files)  # practice results stay in RAPID's own folder
                (index.parent / 'SAME').write_bytes(b'Changed header\n')
                self.assertFalse(panel.start_measurement_for_sample('SAME', queue_run=True))
                self.assertIs(panel._worker, worker)
            self.assertNotEqual(folders[0], folders[1])

    def test_live_results_go_beside_the_sam_file_under_the_instrument_name(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(self._dispose_window, window)
        panel = MeasurementPanel(window)
        window.queue_measurement_labels = lambda name: ['NRM']
        window.measurement_backend = InjectedStation
        window.set_status = lambda message: None
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        window.config = AppConfig()
        window.config.general.data_dir = str(root / 'output')
        window.config.general.backup_dir = str(root / 'backup')
        window.config.general.instrument_name = 'Hargraves Magnetometer'
        index = root / 'KL07' / 'KL07.sam'
        index.parent.mkdir()
        index.write_text('S1\n', encoding='latin-1')
        registrations = read_sample_index_registrations(index)
        window.queue_measurement_source = lambda name: (index, registrations)
        with patch.object(MeasurementWorker, 'start', lambda worker: None):
            self.assertTrue(panel.start_measurement_for_sample('S1', queue_run=True))
        worker = panel._worker
        worker.run()
        self.assertEqual(worker._error_messages, [])
        self.assertIn(' hargrave ', (index.parent / 'S1').read_text(encoding='latin-1'))
        for name in ('S1', 'S1.rmg'):
            self.assertEqual((root / 'backup' / 'KL07' / name).read_bytes(), (index.parent / name).read_bytes())
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_measurement_backend_uses_window_provider(self) -> None:
        backend = NoCommBackend()
        window = _WindowWithBackend(backend)

        resolved = _resolve_measurement_backend(window, NoCommBackend())

        self.assertIs(resolved, backend)

    def test_queue_worker_receives_file_steps_instead_of_global_sequence(self):
        window = QtWidgets.QMainWindow()
        panel = MeasurementPanel(window)
        window._sequence_labels = ['IRM100']
        window.queue_measurement_labels = lambda sample: ['NRM', 'SUSC']
        window.queue_measurement_avg_steps = lambda sample: 3
        window.measurement_backend = lambda: NoCommBackend()
        with tempfile.TemporaryDirectory() as directory:
            window.config = AppConfig()
            window.config.general.data_dir = directory
            window.config.general.sample_dir = directory
            window.config.squid.samples_per_pos = 7
            with patch.object(MeasurementWorker, 'start', lambda worker: None):
                self.assertTrue(panel.start_measurement_for_sample('A', queue_run=True))
            self.assertEqual(panel._worker._labels, ['NRM', 'SUSC'])
            self.assertEqual(panel._worker._samples_per_position, 3)
            panel._on_step_started(1, 'SUSC')
            self.assertEqual(panel._meas_step.text(), '2 / 2')
            self.assertEqual(window._sequence_labels, ['IRM100'])
        window.deleteLater()

    def test_invalid_queue_average_count_creates_no_worker_or_ownership(self):
        window = QtWidgets.QMainWindow()
        self.addCleanup(self._dispose_window, window)
        panel = MeasurementPanel(window)
        window.queue_measurement_labels = lambda sample: ['NRM']
        window.queue_measurement_avg_steps = lambda sample: True
        statuses, acquired = [], []
        window.set_status = statuses.append
        panel._acquire_ownerships = lambda *args, **kwargs: acquired.append(True)
        self.assertFalse(panel.start_measurement_for_sample('A', queue_run=True))
        self.assertIsNone(panel._worker)
        self.assertEqual(acquired, [])
        self.assertIn('AvgSteps', statuses[-1])

    def test_invalid_queue_handoff_creates_no_worker_or_device_lease(self):
        window = QtWidgets.QMainWindow()
        panel = MeasurementPanel(window)
        window._sequence_labels = ['NRM']
        statuses, leases = [], []
        window.set_status = statuses.append
        window.acquire_measurement_device = lambda owner: leases.append(owner)
        def reject(sample):
            raise ValueError('original file sequence changed')
        window.queue_measurement_labels = reject
        self.assertFalse(panel.start_measurement_for_sample('A', queue_run=True))
        self.assertIsNone(panel._worker)
        self.assertEqual(leases, [])
        self.assertIn('original file sequence changed', statuses[-1])
        window.deleteLater()

    def test_measurement_backend_falls_back_when_provider_absent(self) -> None:
        fallback = NoCommBackend()
        resolved = _resolve_measurement_backend(_WindowWithoutBackend(), fallback)
        self.assertIs(resolved, fallback)

    def test_measurement_backend_falls_back_when_provider_returns_invalid_backend(self) -> None:
        fallback = NoCommBackend()
        resolved = _resolve_measurement_backend(_WindowWithBadBackend(), fallback)
        self.assertIs(resolved, fallback)

    def test_measurement_backend_falls_back_when_provider_is_not_callable(self) -> None:
        fallback = NoCommBackend()
        resolved = _resolve_measurement_backend(_WindowWithNonCallableBackendAttr(), fallback)
        self.assertIs(resolved, fallback)

    def test_completed_steps_are_applied_to_plots_dialog(self) -> None:
        panel = MeasurementPanel()
        panel._completed_steps = [
            MeasurementStep(
                demag_label="NRM",
                gdec=0.0,
                ginc=0.0,
                sdec=0.0,
                sinc=0.0,
                moment=1.0,
                error_angle=0.0,
                crdec=0.0,
                crinc=0.0,
                sdx=1.0,
                sdy=0.0,
                sdz=0.0,
                timestamp=datetime(2026, 7, 15, 12, 0, 0),
            ),
            MeasurementStep(
                demag_label="AF20",
                gdec=90.0,
                ginc=45.0,
                sdec=90.0,
                sinc=45.0,
                moment=2.0,
                error_angle=0.0,
                crdec=90.0,
                crinc=45.0,
                sdx=0.0,
                sdy=1.0,
                sdz=-1.0,
                timestamp=datetime(2026, 7, 15, 12, 1, 0),
            ),
        ]
        dialog = PlotsDialog(panel)

        applied = panel._apply_completed_steps_to_plots(dialog)

        self.assertTrue(applied)
        self.assertEqual(dialog._last_plot_data["labels"], ["NRM", "AF20"])
        self.assertAlmostEqual(dialog._last_plot_data["east"][1], 2.0**0.5)
        self.assertAlmostEqual(dialog._last_plot_data["up"][1], -(2.0**0.5))
        self.assertAlmostEqual(dialog._last_plot_data["inclination"][1], 45.0)
        self.assertEqual(dialog._last_plot_data["analysis"]["principal_axis"]["coordinate_frame"], "specimen")
        self.assertTrue(dialog._demo_lbl.text().startswith("READY —"))
        self.assertIn("Current measurement run", dialog.quicklook_summary()["provenance"]["statement"])
        dialog.deleteLater()

    def test_successful_run_publishes_quicklook_before_notifying_completion(self) -> None:
        window = QtWidgets.QMainWindow()
        self.addCleanup(self._dispose_window, window)
        panel = MeasurementPanel(window)
        window._sequence_labels = ['NRM']
        window.config = AppConfig()
        window.measurement_backend = NoCommBackend
        completed = []
        with tempfile.TemporaryDirectory() as td:
            window.config.general.data_dir = td
            bundle = Path(td) / 'SAMPLE_A' / 'SIMULATED'
            quicklook = bundle / 'quicklook.json'
            panel.sample_run_finished.connect(
                lambda aborted, sample: completed.append(
                    (aborted, sample, quicklook.exists())
                )
            )

            self.assertTrue(panel.start_measurement_for_sample('SAMPLE_A'))
            deadline = QtCore.QElapsedTimer()
            deadline.start()
            while panel.is_active() and deadline.elapsed() < 15_000:
                self._app.processEvents()
                QtCore.QThread.msleep(5)
            self.assertEqual(completed, [(False, 'SAMPLE_A', True)])
            payload = json.loads(quicklook.read_text(encoding='utf-8'))
            index = json.loads((bundle / 'artifact_index.json').read_text(encoding='utf-8'))
            entry, = [artifact for artifact in index['artifacts'] if artifact['name'] == 'quicklook_summary']
            self.assertEqual(entry['size_bytes'], quicklook.stat().st_size)
            self.assertEqual(entry['sha256'], hashlib.sha256(quicklook.read_bytes()).hexdigest())

        self.assertEqual(payload['step_count'], 1)
        self.assertEqual(payload['labels'], ['NRM'])
        self.assertTrue(payload['provenance']['simulated'])

    def test_simulated_run_quicklook_is_marked_in_dialog(self) -> None:
        panel = MeasurementPanel()
        panel._current_run_simulated = True
        panel._completed_steps = [
            MeasurementStep(
                demag_label="NRM",
                gdec=0.0,
                ginc=0.0,
                sdec=0.0,
                sinc=0.0,
                crdec=0.0,
                crinc=0.0,
                moment=1.0,
                error_angle=0.0,
                sdx=1.0,
                sdy=0.0,
                sdz=0.0,
                timestamp=datetime(2026, 7, 15, 12, 0, 0),
            )
        ]
        dialog = PlotsDialog(panel)
        try:
            self.assertTrue(panel._apply_completed_steps_to_plots(dialog))
            self.assertEqual(dialog._demo_lbl.property("status"), "simulated")
            self.assertIn("not hardware evidence", dialog._demo_lbl.text())
        finally:
            dialog.deleteLater()
            panel.deleteLater()

    def test_completed_cycle_populates_live_stats_grid(self) -> None:
        panel = MeasurementPanel()
        step = MeasurementStep(
            demag_label="NRM",
            gdec=45.0,
            ginc=35.0,
            sdec=45.0,
            sinc=35.0,
            moment=4.0,
            error_angle=0.0,
            crdec=45.0,
            crinc=35.0,
            sdx=2.0,
            sdy=2.0,
            sdz=2.0,
        )

        panel._on_step_complete(StepResult(step, 0.0, 0, 1))

        self.assertEqual(panel._avg_moment.text(), "4.000e+00 emu")
        self.assertEqual(panel._avg_dec.text(), "45.0 deg")
        self.assertEqual(panel._avg_inc.text(), "35.0 deg")
        self.assertEqual(panel._delta_x.text(), "0.000e+00")
        self.assertEqual(panel._ratio_y.text(), "0.00")
        self.assertEqual(panel._sig_drift.text(), "stable")
        self.assertEqual(panel._sig_holder.text(), "N/A")
        self.assertEqual(panel._sig_induced.text(), "N/A")
        panel.deleteLater()


class TestMeasurementPanelHolderStats(unittest.TestCase):
    """Holder identity, magnitude, age, and validity must be visible."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def _panel(self) -> MeasurementPanel:
        return MeasurementPanel()

    def test_coordinate_controls_replot_and_refresh_direction_readouts(self):
        from dataclasses import replace
        panel = self._panel()
        self.addCleanup(panel.deleteLater)
        step = MeasurementStep('NRM', gdec=150., ginc=10., sdec=175., sinc=20., moment=2.,
            error_angle=0., crdec=30., crinc=0., sdx=2., sdy=0., sdz=0., core_orientation_available=True)
        panel._on_step_complete(StepResult(step, 0., 0, 1))
        self.assertEqual(panel._calc_dec.text(), '30.0')
        panel._coord_geo.click()
        self.assertEqual((panel._calc_dec.text(), panel._avg_inc.text()), ('150.0', '10.0 deg'))
        self.assertEqual(list(panel._plot_traces['dec']), [150.])
        panel._coord_bed.click()
        self.assertEqual(list(panel._plot_traces['inc']), [20.])

        class Plot:
            def set_data(self, *vectors, **kwargs):
                self.data = vectors
                self.frame = kwargs.get("coordinate_frame")

        plot = Plot()
        self.assertTrue(panel._apply_completed_steps_to_plots(plot))
        self.assertEqual(plot.frame, "tilt-corrected")
        self.assertLess(plot.data[0][0], 0.)
        self.assertLess(plot.data[2][0], 0.)

        panel._clear_measurement_plot()
        panel._on_step_complete(StepResult(replace(step, core_orientation_available=False), 0., 0, 1))
        self.assertTrue(panel._coord_core.isChecked())
        self.assertFalse(panel._coord_geo.isEnabled())
        self.assertFalse(panel._coord_bed.isEnabled())

    def test_collection_quality_overrides_last_block_and_resets_for_tuple_steps(self):
        from rapid_main.block_statistics import block_collection_statistics
        from rapid_main.magnetometer import BracketedMeasurementBlock
        from rapid_main.measurement_worker import _build_step
        block = BracketedMeasurementBlock((0., 0., 0.), ((2., 0., 1.),) * 4, (0., 0., 0.))
        collection = block_collection_statistics((block, block))
        step = _build_step('NRM', 0., 0., 1e-5, '', datetime.now(), collection.fischer_sd_deg)
        panel = self._panel()
        self.addCleanup(panel.deleteLater)
        panel._on_step_complete(StepResult(step, 0., 0, 1, collection_stats=collection))
        self.assertEqual(panel._avg_csd.text(), f'{collection.fischer_sd_deg:.2f} deg')
        self.assertIn('8 positions', panel._avg_csd.toolTip())
        self.assertEqual(panel._sig_holder.text(), f'{collection.sig_holder:.2f}')
        self.assertEqual(panel._sig_induced.text(), f'{collection.sig_induced:.2f}')
        self.assertEqual(panel._sig_drift.text(), f'{collection.sig_drift:.2f}')
        panel._on_step_complete(StepResult(step, 0., 0, 1))
        self.assertEqual(panel._sig_holder.text(), 'N/A')
        self.assertEqual(panel._sig_induced.text(), 'N/A')
        self.assertIn('RMS directional spread', panel._avg_csd.toolTip())

    def test_specimen_line_reports_the_applied_decision(self):
        from rapid_main.magnetometer import BracketedMeasurementBlock
        from rapid_main.measurement_worker import _build_step
        from rapid_main.specimen_reduction import reduce_specimen

        panel = self._panel()
        self.addCleanup(panel.deleteLater)
        zero = (0., 0., 0.)
        for path, vector, action, ratio in (
            ("ignored", zero, "holder ignored (below drift); average baseline", "N/A"),
            ("subtracted", (0., 0., 1e-5), "holder subtracted", "2.00"),
        ):
            block = BracketedMeasurementBlock(zero, ((1., 0., 3.),) * 4, zero,
                holder_decision=path, holder_moment_emu=vector)
            result = reduce_specimen(block)
            step = _build_step("NRM", *result.moment_emu, "", datetime.now())
            panel._on_step_complete(StepResult(step, 0., 0, 1, block_result=result))
            self.assertEqual(panel._holder_summary.text(), f"NRM: {action}")
            self.assertEqual(panel._sig_holder.text(), ratio)

    def test_absent_holder_is_shown_as_none_with_the_reason(self) -> None:
        from rapid_main.holder_state import HolderStateStore

        panel = self._panel()
        status = HolderStateStore().status()

        panel._update_holder_stats(None, status)

        self.assertEqual(panel._holder_id.text(), "None")
        self.assertIn("No holder measurement", panel._holder_id.toolTip())
        self.assertEqual(panel._sig_holder.text(), "N/A")
        self.assertEqual(panel._sig_induced.text(), "N/A")

    def test_weak_holder_decision_and_warnings_clear_with_status(self):
        from rapid_main.holder_measurement import HolderMeasurementService
        from rapid_main.holder_state import HolderStateStore
        from rapid_main.magnetometer import BracketedMeasurementBlock

        panel = self._panel()
        self.addCleanup(panel.deleteLater)
        store = HolderStateStore()
        zero = (0., 0., 0.)
        block = BracketedMeasurementBlock(zero, (zero,) * 4, zero)
        outcome = HolderMeasurementService(lambda: block, store).measure(holder_id="empty")
        panel.show_holder_status(store.status())
        self.assertEqual(panel._holder_summary.text(), outcome.summary)
        self.assertIn("Holder below drift", panel._holder_summary.text())
        self.assertIn("ignored; specimens use the average baseline", panel._holder_summary.text())
        self.assertIn("3σ", panel._holder_summary.text())
        self.assertIn("3 blocks", panel._holder_summary.text())
        strong = BracketedMeasurementBlock(zero, ((0., 0., 1.),) * 4, zero)
        HolderMeasurementService(lambda: strong, store).measure(holder_id="strong")
        panel.show_holder_status(store.status())
        self.assertIn("Holder above drift", panel._holder_summary.text())
        self.assertIn("subtracted from specimens", panel._holder_summary.text())
        panel.show_holder_status(None)
        self.assertEqual(panel._holder_summary.text(), "")

    def test_valid_holder_renders_identity_magnitude_and_age(self) -> None:
        from datetime import timedelta, timezone

        from rapid_main.holder_state import HolderCorrection, HolderMetrics, HolderStateStore

        now = datetime(2026, 8, 29, 12, 0, 0, tzinfo=timezone.utc)
        correction = HolderCorrection(
            holder_id="HOLDER-A",
            positions=((0.1, 0.0, 0.0), (0.0, 0.1, 0.0), (-0.1, 0.0, 0.0), (0.0, -0.1, 0.0)),
            measured_at_iso=(now - timedelta(minutes=30)).isoformat(),
            metrics=HolderMetrics(magnitude_emu=1.5e-6, asymmetry_ratio=0.02),
        )
        store = HolderStateStore(clock=lambda: now)
        store.install(correction)

        panel = self._panel()
        panel._update_holder_stats(None, store.status())

        self.assertEqual(panel._holder_id.text(), "HOLDER-A")
        self.assertEqual(panel._holder_moment.text(), "1.500e-06 emu")
        self.assertEqual(panel._holder_age.text(), "30 min")

    def test_stale_holder_is_labelled_invalid(self) -> None:
        from datetime import timedelta, timezone

        from rapid_main.holder_state import HolderCorrection, HolderStateStore

        now = datetime(2026, 8, 29, 12, 0, 0, tzinfo=timezone.utc)
        correction = HolderCorrection(
            holder_id="HOLDER-B",
            positions=((0.1, 0.0, 0.0),) * 4,
            measured_at_iso=(now - timedelta(days=3)).isoformat(),
        )
        store = HolderStateStore(clock=lambda: now)
        store.install(correction)

        panel = self._panel()
        panel._update_holder_stats(None, store.status())

        self.assertIn("invalid", panel._holder_id.text())
        self.assertIn("stale", panel._holder_id.toolTip())
        self.assertEqual(panel._holder_age.text(), "72.0 h")

    def test_block_result_supplies_the_signal_ratios(self) -> None:
        from rapid_main.magnetometer import BracketedMeasurementBlock, reduce_bracketed_measurement

        block = BracketedMeasurementBlock(
            zero_before=(0.0, 0.0, 0.0),
            positions=(
                (1.0, 0.0, 0.5),
                (0.0, 1.0, 0.5),
                (-1.0, 0.0, 0.5),
                (0.0, -1.0, 0.5),
            ),
            zero_after=(0.001, 0.0, 0.0),
            holder_positions=((0.01, 0.0, 0.0), (0.0, 0.01, 0.0), (-0.01, 0.0, 0.0), (0.0, -0.01, 0.0)),
        )
        result = reduce_bracketed_measurement(block)

        panel = self._panel()
        panel._update_holder_stats(result, None)

        self.assertEqual(panel._sig_holder.text(), f"{result.sig_holder:.2f}")
        self.assertEqual(panel._sig_induced.text(), f"{result.sig_induced:.2f}")
        self.assertNotEqual(panel._sig_holder.text(), "N/A")
