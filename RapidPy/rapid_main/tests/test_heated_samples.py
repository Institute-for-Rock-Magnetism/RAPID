"""TT steps: samples heated outside RAPID, measured in the queue and added to their earlier steps."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from rapid_main.app import MainWindow
from rapid_main.data_model import SpecimenMeta
from rapid_main.io import bundle_history
from rapid_main.io.specimen_writer import write_header
from rapid_main.measurement_worker import MeasurementWorker
from rapid_main.offline_profile import offline_profile
from rapid_main.queue_compiler import QueueOptions, QueueSample, compile_queue
from rapid_main.queue_field_outputs import require_nrm_plan
from rapid_main.queue_preparation import prepare_queue
from rapid_main.thermal import preheated_label
from rapidpy_common.specimen_paths import record_path
from rapidpy_common.hardware_safety import HardwareSafetyError
from rapidpy_common.paths import absolute_io_path
from tests.offline_window import offline_main_window
from tests.test_measurement_worker import ReturnAwareBackend
from tests.test_queue_nrm_tray import NativeTrayFixture
from tests.test_sample_loading import write_set

HEATING = dict(label="TT250", simulated=False, file="KL07.sam", operator="Operator",
               timestamp_iso="2026-12-16T20:00:00+00:00", statement="Heated outside RAPID and cooled to room temperature")


def labels_in(folder):
    return json.loads(record_path(folder, "provenance.json").read_text(encoding="utf-8"))["labels"]


class LiveBackend(ReturnAwareBackend):
    """A live backend that would fail on any attempt to apply a thermal step."""

    def validate_treatment_plan(self, labels):
        if any(label.startswith("TT") for label in labels):
            raise AssertionError("A heated sample has no treatment to validate.")
        return super().preflight()

    def set_measurement_context(self, **context):
        self.context = context


class HeatedRuleTests(unittest.TestCase):
    def test_one_thermal_step_and_only_first(self):
        self.assertEqual(preheated_label(("TT250",)), "TT250")
        self.assertEqual(preheated_label(("TT250", "AF5")), "TT250")
        self.assertIsNone(preheated_label(("NRM", "AF5")))
        for labels in (("NRM", "TT250"), ("TT250", "TT300")):
            with self.subTest(labels), self.assertRaisesRegex(ValueError, "Heat the samples first"):
                preheated_label(labels)

    def test_queue_without_pulse_cutoff_takes_heated_samples_but_no_field_steps(self):
        def plan(*labels):
            rows = [QueueSample("S1", "F1", 1, measurement_labels=labels, measurement_step_count=len(labels))]
            return dict(commands=[asdict(item) for item in compile_queue(rows, QueueOptions(), strict=True)],
                        samples=[asdict(row) for row in rows])

        require_nrm_plan(plan("TT250"))
        for labels in (("TT250", "AF5"), ("TT250", "IRM100G"), ("NRM", "TT250"), ("AF5",), ("TT",)):
            with self.subTest(labels), self.assertRaises(HardwareSafetyError):
                require_nrm_plan(plan(*labels))


class HeatedWorkerTests(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(tempfile.TemporaryDirectory())) / "S1"
        self.meta = SpecimenMeta("S1")

    def measure(self, labels, *, heating=None, backend=None):
        backend = backend or LiveBackend()
        worker = MeasurementWorker(self.meta, list(labels), self.output, backend=backend, operator="Operator",
                                   run_id=f"run-{uuid.uuid4().hex}", external_heating=heating)
        errors = []
        worker.error_occurred.connect(errors.append)
        worker.run()
        self.assertEqual(errors, [])
        return backend

    def test_step_is_measured_without_treatment_and_added_to_the_file(self):
        self.measure(["NRM"])
        before = (self.output / "S1").read_bytes()
        backend = self.measure(["TT250"], heating=HEATING)
        self.assertEqual(backend.step_calls, [])
        self.assertEqual(backend.context["treatment_label"], "TT250")
        self.assertGreater(backend.squid_calls, 0)
        self.assertTrue((self.output / "S1").read_bytes().startswith(before))
        self.assertEqual(labels_in(self.output), ["NRM", "TT250"])
        self.assertIn("523.15", (self.output / "measurements.txt").read_text(encoding="utf-8"))
        saved = json.loads((self.output / "provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["external_heating"], HEATING)
        # Measuring the same step again keeps both, as VB6 did.
        self.measure(["TT250"], heating=HEATING)
        self.assertEqual(labels_in(self.output), ["NRM", "TT250", "TT250"])

    def test_first_step_can_be_thermal_and_later_steps_are_treated(self):
        backend = self.measure(["TT250", "AF5"], heating=HEATING)
        self.assertEqual(backend.step_calls, ["AF5"])
        self.assertEqual(labels_in(self.output), ["TT250", "AF5"])

    def test_confirmation_must_match_the_step(self):
        for labels, heating in ((["TT300"], HEATING), (["NRM"], HEATING), (["TT250"], dict(HEATING, simulated=True))):
            with self.subTest(labels), self.assertRaisesRegex(ValueError, "heating confirmation"):
                MeasurementWorker(self.meta, labels, self.output, backend=LiveBackend(), external_heating=heating)

    def test_edited_copy_is_archived_and_a_new_one_starts(self):
        self.measure(["NRM"])
        edited = (self.output / "S1").read_bytes() + b"edited\n"
        (self.output / "S1").write_bytes(edited)
        backend = LiveBackend()
        MeasurementWorker(self.meta, ["TT250"], self.output, backend=backend, external_heating=HEATING).run()
        self.assertGreater(backend.squid_calls, 0)
        self.assertEqual(labels_in(self.output), ["TT250"])
        saved = json.loads((self.output / "provenance.json").read_text(encoding="utf-8"))
        self.assertTrue(saved["series_restarted"])
        with bundle_history.open_bundle_archive((self.output / saved["previous_publication"]["relative_path"]).parent,
                                                expected_id=saved["previous_publication"]["archive_id"]) as archive:
            self.assertEqual(archive.read("S1"), edited)


class HeatedPreparationTests(unittest.TestCase):
    def test_misplaced_step_is_refused_before_the_queue_starts(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        rows = [QueueSample("S1", "F1", 1, measurement_labels=("NRM", "TT250"), measurement_step_count=2)]
        with self.assertRaisesRegex(ValueError, "TT250 can't follow another step"):
            prepare_queue(rows, QueueOptions(), labels=(), routine_labels=(), output=folder, simulated=False)
        # Practice runs can still model a whole thermal plan.
        prepare_queue(rows, QueueOptions(), labels=(), routine_labels=(), output=folder, simulated=True)


    def test_a_sample_file_open_elsewhere_is_found_before_the_queue_starts(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        index = write_set(root, "KL07", 1)
        rows = [QueueSample("KL07-01", os.path.normcase(str(index)), 1, measurement_labels=("TT250",),
                            source_file=str(index))]
        inputs = dict(labels=(), routine_labels=(), output=root / "data", simulated=False)
        write_header(index.parent / "KL07-01", SpecimenMeta("KL07-01", comment="core"))
        prepare_queue(rows, QueueOptions(), **inputs)
        real_open = Path.open

        def busy(path, mode="r", *args, **kwargs):
            if path.name == "KL07-01" and "+" in mode:
                raise PermissionError(13, "in use")
            return real_open(path, mode, *args, **kwargs)

        with patch.object(Path, "open", busy):
            with self.assertRaisesRegex(ValueError, "Close any program"):
                prepare_queue(rows, QueueOptions(), **inputs)
            prepare_queue(rows, QueueOptions(), **{**inputs, "simulated": True})  # practice leaves the file alone


class HeatedNativeStartTests(NativeTrayFixture, unittest.TestCase):
    """The real queue start, with injected serial, ADwin and MCC interfaces."""

    def setUp(self):
        super().setUp()
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.window = offline_main_window()
        self.addCleanup(self.window.deleteLater)
        self.window.config = self.cfg
        self.window._measurement_backend, self.window._vacuum_backend = self.backend, self.vacuum
        self.backend._backend_errors = []
        self.heated = [QueueSample(f"Tray-{i:02}", "F1", i, measurement_labels=("TT250",)) for i in (1, 2)]

    def start(self, *answers):
        with (patch.object(self.window, "isVisible", return_value=True),
              patch.object(QtWidgets.QApplication, "platformName", return_value="windows"),
              patch.object(QtWidgets.QMessageBox, "critical") as critical,
              patch.object(QtWidgets.QMessageBox, "question", side_effect=answers) as ask,
              patch.object(self.window, "_start_queue_command_worker")):
            started = self.window.start_queue_run(self.heated, QueueOptions())
        self.assertFalse(critical.called, critical.call_args)
        return started, ask

    def test_declining_the_heating_question_starts_nothing(self):
        buttons = QtWidgets.QMessageBox.StandardButton
        started, ask = self.start(buttons.No)
        self.assertFalse(started)
        self.assertIn("F1: 250 °C, 2 samples", ask.call_args.args[2])
        self.assertEqual(ask.call_args.args[-1], buttons.No)
        self.assertIsNone(self.store.pending())
        self.assertFalse(self.commands or self.writes)

    def test_confirmation_is_journaled_and_reaches_the_measurement(self):
        yes = QtWidgets.QMessageBox.StandardButton.Yes
        started, ask = self.start(yes, yes, yes)  # heated, rod empty, pulse supply off
        self.assertTrue(started)
        self.assertEqual(ask.call_count, 3)
        window = self.window
        try:
            window._queue_current_command = window._queue_loaded_command = next(
                item for item in window._queue_plan if item.command_type == "Meas")
            heating = window.queue_external_heating("Tray-01")
            self.assertEqual((heating["label"], heating["operator"], heating["simulated"]), ("TT250", "Operator", False))
            worker = MeasurementWorker(SpecimenMeta("Tray-01"), ["TT250"], self.path.parent / "out",
                                       backend=LiveBackend(), external_heating=heating)
            worker.run()
            self.assertEqual(labels_in(self.path.parent / "out"), ["TT250"])
        finally:
            window._queue_native_session.release()
            window._queue_native_session = window._queue_native_startup = None
            window._queue_active = False
            window._release_queue_lease()


class PracticeQueueTests(unittest.TestCase):
    def test_nrm_then_heated_run_share_one_file(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, absolute_io_path(root))
        config = self.enterContext(offline_profile(root))
        # Deep enough that paired Up and Down files pass Windows' 260-character limit.
        samples = root / "a-data-folder-name-long-enough-to-matter" / "samples"
        write_set(samples, "KL07", 2)
        config.general.data_dir = str(samples)
        config.save()
        window = MainWindow()
        queue, files = window._sample_queue, window._sample_queue.files
        for kind in ("critical", "warning"):
            self.enterContext(patch.object(QtWidgets.QMessageBox, kind, side_effect=lambda *args: self.fail(args[2])))

        def run():
            queue.show_page(1)
            self.assertTrue(queue.add_to_list())
            queue._run_btn.click()
            deadline = time.monotonic() + 60
            while window._has_active_automation():
                app.processEvents()
                if time.monotonic() > deadline:
                    self.fail(window._sb_status.text())
                QtCore.QThread.msleep(5)
            self.assertEqual({row["status"] for row in queue.row_snapshot()}, {"Done"}, window._sb_status.text())

        packing = self.enterContext(patch.object(window, "pack_record"))
        try:
            files.start()
            files.add_button.click()
            run()
            # Each sample as soon as it is finished, here Up and then Down.
            packed = {path.parts[path.parts.index("detailed_records") + 1]
                      for path in (call.args[0] for call in packing.call_args_list)}
            self.assertEqual(len(packed), 2)
            queue._clear_table()
            files.type_buttons["TT"].click()
            files.level.setValue(250)
            files.add_button.click()
            run()
            published = [path.parent for path in samples.rglob("SIMULATED/detailed_provenance.json")]
            self.assertEqual(len(published), 2)
            for folder in published:
                self.assertEqual(labels_in(folder), ["NRM", "TT250"])
                index = json.loads((folder / "detailed_artifact_index.json").read_text(encoding="utf-8"))
                seals = [item["relative_path"] for item in index["artifacts"]
                         if item["name"] == "acquisition_progress:accepted.json"]
                self.assertEqual(len(seals), 1)
                self.assertGreater(len(str(folder / seals[0])), 260)
                self.assertTrue(absolute_io_path(folder / seals[0]).is_file())
        finally:
            window._confirm_shutdown(prompt=False)
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
