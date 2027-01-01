"""Transactional output, simulation isolation, and metadata provenance."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from rapid_main.data_model import MeasurementStep, SampleIndexRegistration, SampleIndexRegistrations, SpecimenMeta
from rapid_main.hardware_contracts import NoCommBackend, PreflightResult
from rapid_main.io.measurement_bundle import (
    SIMULATED_SUBDIR,
    SIMULATION_MARKER_FILE,
    BundleNotCommittedError,
    MeasurementBundleWriter,
)
from rapid_main.magnetometer import (
    reduce_bracketed_measurement,
    BlockAudit,
    BracketedMeasurementBlock,
    ObservationIntegrityError,
)
from rapid_main.measurement_worker import MeasurementWorker
from rapid_main.specimen_metadata import resolve_specimen_meta


def _meta(name: str = "OUT01") -> SpecimenMeta:
    return SpecimenMeta(name=name, comment="test specimen", volume=10.5, sample="OUT01", site="SITE", location="LOC")


def _step(label: str, moment: float = 1.0e-6) -> MeasurementStep:
    return MeasurementStep(
        demag_label=label,
        gdec=10.0,
        ginc=20.0,
        sdec=10.0,
        sinc=20.0,
        moment=moment,
        error_angle=1.0,
        crdec=10.0,
        crinc=20.0,
        sdx=1.0e-6,
        sdy=2.0e-6,
        sdz=3.0e-6,
        operator="opr",
        timestamp=datetime(2026, 8, 29, 12, 0, 0),
    )


class TransactionalBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_abort_leaves_no_accepted_output(self) -> None:
        writer = MeasurementBundleWriter(self.tmp, _meta())
        writer.append_step(_step("NRM"))

        writer.abort()

        self.assertFalse(writer.paths.specimen_file.exists())
        self.assertFalse(writer.paths.rmg_file.exists())
        self.assertFalse(writer.paths.magic_measurements_file.exists())
        self.assertEqual(list(self.tmp.glob(".rapidpy-pending*")), [])

    def test_exception_inside_the_context_manager_aborts(self) -> None:
        with self.assertRaises(RuntimeError):
            with MeasurementBundleWriter(self.tmp, _meta()) as writer:
                writer.append_step(_step("NRM"))
                raise RuntimeError("simulated crash mid-run")

        self.assertFalse((self.tmp / "OUT01").exists())

    def test_commit_publishes_every_target_and_clears_staging(self) -> None:
        with MeasurementBundleWriter(self.tmp, _meta()) as writer:
            writer.append_step(_step("NRM"))
            writer.append_step(_step("AF20"))

        self.assertTrue((self.tmp / "OUT01").exists())
        self.assertTrue((self.tmp / "OUT01.rmg").exists())
        self.assertTrue((self.tmp / "measurements.txt").exists())
        self.assertTrue((self.tmp / "specimens.txt").exists())
        self.assertEqual(list(self.tmp.glob(".rapidpy-pending*")), [])

    def test_use_after_commit_is_refused(self) -> None:
        writer = MeasurementBundleWriter(self.tmp, _meta())
        writer.append_step(_step("NRM"))
        writer.commit()

        with self.assertRaises(BundleNotCommittedError):
            writer.append_step(_step("AF20"))

    def test_resume_skips_labels_already_published(self) -> None:
        with MeasurementBundleWriter(self.tmp, _meta()) as first:
            first.append_step(_step("NRM"))
            first.append_step(_step("AF20"))
        first_specimen = (self.tmp / "OUT01").read_text(encoding="latin-1")

        with MeasurementBundleWriter(self.tmp, _meta(), resume=True) as second:
            self.assertFalse(second.append_step(_step("NRM")))
            self.assertFalse(second.append_step(_step("AF20")))
            self.assertTrue(second.append_step(_step("AF40")))
            self.assertEqual(second.skipped_labels, ("NRM", "AF20"))

        resumed = (self.tmp / "OUT01").read_text(encoding="latin-1")
        self.assertTrue(resumed.startswith(first_specimen))
        self.assertEqual(resumed.count("NRM"), 1)
        self.assertEqual(resumed.count("AF  20"), 1)
        self.assertEqual(resumed.count("AF  40"), 1)

    def test_provenance_records_metadata_and_holder_association(self) -> None:
        with MeasurementBundleWriter(self.tmp, _meta()) as writer:
            writer.append_step(_step("NRM"))
            writer.set_provenance(
                holder_record_id="holder@2026-08-29T12:00:00+00:00",
                run_id="run-42",
                config_hash="cfg-abc",
            )

        payload = json.loads((self.tmp / "provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["specimen"], "OUT01")
        self.assertEqual(payload["sample"], "OUT01")
        self.assertEqual(payload["site"], "SITE")
        self.assertEqual(payload["location"], "LOC")
        self.assertEqual(payload["comment"], "test specimen")
        self.assertEqual(payload["volume_cm3"], 10.5)
        self.assertEqual(payload["holder_record_id"], "holder@2026-08-29T12:00:00+00:00")
        self.assertEqual(payload["run_id"], "run-42")
        self.assertEqual(payload["labels"], ["NRM"])
        self.assertFalse(payload["simulated"])


class SimulationIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_simulated_output_never_lands_in_the_production_path(self) -> None:
        with MeasurementBundleWriter(self.tmp, _meta(), simulated=True) as writer:
            writer.append_step(_step("NRM"))

        self.assertFalse((self.tmp / "OUT01").exists())
        published = self.tmp / SIMULATED_SUBDIR
        self.assertTrue((published / "OUT01").exists())
        marker = (published / SIMULATION_MARKER_FILE).read_text(encoding="utf-8")
        self.assertIn("SIMULATED RUN", marker)
        payload = json.loads((published / "provenance.json").read_text(encoding="utf-8"))
        self.assertTrue(payload["simulated"])

    def test_simulated_output_can_be_enabled_for_a_deliberate_test(self) -> None:
        with MeasurementBundleWriter(
            self.tmp, _meta(), simulated=True, allow_simulated_production_output=True
        ) as writer:
            writer.append_step(_step("NRM"))

        self.assertTrue((self.tmp / "OUT01").exists())
        self.assertIn("SIMULATED RUN", (self.tmp / SIMULATION_MARKER_FILE).read_text(encoding="utf-8"))

    def test_worker_labels_a_simulated_run_everywhere(self) -> None:
        calibration_ref = {
            "record_id": "calibration-squid-v003-example",
            "procedure_id": "calibration/squid",
            "version": 3,
            "artifact_sha256": "a" * 64,
        }
        worker = MeasurementWorker(
            meta=_meta("SIM01"),
            labels=["NRM"],
            output_dir=self.tmp,
            backend=NoCommBackend(),
            operator="opr",
            calibration_records=[calibration_ref],
        )
        warnings: list[str] = []
        worker.preflight_warning.connect(warnings.append)
        worker.run()

        self.assertTrue(any("SIMULATED RUN" in message for message in warnings))
        published = self.tmp / SIMULATED_SUBDIR
        summary = json.loads((published / "workflow_summary.json").read_text(encoding="utf-8"))
        self.assertTrue(summary["simulated"])
        self.assertIn("SIMULATED RUN", summary["simulation_statement"])
        index = json.loads((published / "artifact_index.json").read_text(encoding="utf-8"))
        self.assertTrue(index["simulated"])
        self.assertEqual(
            index["calibration_record_ids"],
            ["calibration-squid-v003-example"],
        )
        self.assertTrue((published / "SIM01").exists())
        self.assertFalse((self.tmp / "SIM01").exists())
        self.assertFalse((self.tmp / "workflow_summary.json").exists())
        self.assertFalse((self.tmp / "communication.tsv").exists())
        self.assertFalse((self.tmp / "susceptibility.json").exists())
        self.assertFalse((self.tmp / "artifact_index.json").exists())
        provenance = json.loads(
            (published / "provenance.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            provenance["calibration_record_ids"],
            ["calibration-squid-v003-example"],
        )
        self.assertEqual(provenance["calibration_records"], [calibration_ref])
        self.assertEqual(
            summary["calibration_record_ids"],
            ["calibration-squid-v003-example"],
        )

    def test_live_worker_rejects_mid_run_simulated_block_before_state_mutation(self) -> None:
        worker = MeasurementWorker(
            meta=_meta("LIVE01"),
            labels=["NRM"],
            output_dir=self.tmp,
            backend=object(),
        )
        block = SimpleNamespace(audit=SimpleNamespace(simulated=True))
        result = object()

        with self.assertRaisesRegex(ObservationIntegrityError, "declared as live"):
            worker._record_block_evidence(block, result)  # type: ignore[arg-type]

        self.assertIsNone(worker._last_block_result)
        self.assertIsNone(worker._last_block_audit)


class _RejectingBackend:
    """Backend whose every block carries a one-flux-count step on X."""

    simulated = False
    flux_discontinuity_retries = 2

    def __init__(self, *, recover: bool) -> None:
        self._recover_enabled = recover
        self.recover_calls = 0
        self.reads = 0
        self.safe_state_calls = 0
        if recover:
            self.recover_flux_count_discontinuity = self._recover

    def preflight(self) -> PreflightResult:
        return PreflightResult.pass_ok()

    def is_available(self) -> bool:
        return True

    def set_demag_step(self, label: str) -> None:
        del label

    def read_susceptibility(self) -> float:
        return 0.0

    def return_to_safe_state(self) -> None:
        self.safe_state_calls += 1

    def read_squid(self) -> BracketedMeasurementBlock:
        self.reads += 1
        return BracketedMeasurementBlock(
            zero_before=(0.0, 0.0, 0.0),
            positions=(
                (1.0, 0.0, 0.0),
                (0.0, 1.0, 0.0),
                (-1.0, 0.0, 0.0),
                (0.0, -1.0, 0.0),
            ),
            zero_after=(0.0, 0.106, 0.0),
            audit=BlockAudit(block_id=f"block-{self.reads}", holder_record_id="holder@t0"),
        )

    def _recover(self, validation) -> None:
        self.recover_calls += 1


class RejectedBlockLeavesNoOutputTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, backend) -> tuple[list[str], list[bool]]:
        worker = MeasurementWorker(
            meta=_meta("REJ01"),
            labels=["NRM", "AF20"],
            output_dir=self.tmp,
            backend=backend,
            operator="opr",
        )
        errors: list[str] = []
        finished: list[bool] = []
        worker.error_occurred.connect(errors.append)
        worker.run_finished.connect(finished.append)
        self.notes: list[str] = []
        worker.squid_note.connect(self.notes.append)
        worker.run()
        self.worker = worker
        return errors, finished

    def test_every_repeat_and_the_kept_block_are_noted_for_the_run_log(self) -> None:
        self._run(_RejectingBackend(recover=True))

        self.assertEqual(self.notes[:3], [
            "NRM: SQUID block repeated (try 2 of 3), Y jumped 0.106",
            "NRM: SQUID block repeated (try 3 of 3), Y jumped 0.106",
            "NRM: kept SQUID try 3 of 3 although it failed, Y jumped 0.106. Measure this sample again."])
        self.assertEqual(len(self.notes), 6)  # the same three for AF20
        self.assertEqual(self.worker.large_jumps, [])

    def test_strong_block_with_a_jump_is_noted_and_never_repeated(self) -> None:
        # Moments and X jumps of CUP-034, CUP-007 and CUP-006 in the tray run of 31 Dec 2026.
        for moment, jump, part, named in ((5343., 45.587, "0.85%", True), (2445., 2.279, "0.093%", False),
                                          (2507., .09, "", False)):
            with self.subTest(moment=moment):
                backend = _RejectingBackend(recover=True)
                block = BracketedMeasurementBlock(
                    (0., 0., 0.), ((moment, 0., 0.), (0., moment, 0.), (-moment, 0., 0.), (0., -moment, 0.)),
                    (-jump, 0., 0.), audit=BlockAudit(block_id="strong", holder_record_id="holder@t0"))

                def read(block=block, backend=backend):
                    backend.reads += 1
                    return block

                backend.read_squid = read
                self._tmp.cleanup()
                self._tmp = tempfile.TemporaryDirectory()
                self.tmp = Path(self._tmp.name)
                errors, finished = self._run(backend)
                self.assertEqual((errors, finished, backend.reads, backend.recover_calls), ([], [False], 2, 0))
                self.assertEqual(self.worker.kept_rejections, [])
                self.assertEqual(len(self.notes), 2 if part else 0)
                if part:
                    self.assertIn(f"NRM: accepted without a repeat, X jumped {jump:.3f}, {part} of the moment", self.notes[0])
                self.assertEqual([label for label, _ in self.worker.large_jumps], ["NRM", "AF20"] if named else [])

    def test_last_of_three_rejected_blocks_is_kept_and_the_run_goes_on(self) -> None:
        backend = _RejectingBackend(recover=True)

        errors, finished = self._run(backend)

        self.assertEqual(errors, [])
        self.assertEqual(finished, [False])
        self.assertEqual((backend.reads, backend.recover_calls), (6, 4))
        summary = json.loads((self.tmp / "workflow_summary.json").read_text(encoding="utf-8"))
        self.assertIn("blocks_kept_after_rejection", json.dumps(summary))
        self.assertIn("discontinuous bracketing zeros", json.dumps(summary))
        self.assertTrue((self.tmp / "REJ01.rmg").exists() or (self.tmp / "REJ01").exists())

    def test_queue_end_message_names_the_kept_samples(self) -> None:
        from rapid_main.app import MainWindow

        window = SimpleNamespace()
        self.assertEqual(MainWindow._kept_blocks_notice(window), "")
        MainWindow.note_kept_blocks(window, "S7", (("NRM", "jump"),))
        MainWindow.note_kept_blocks(window, "S8", ())
        self.assertIn("S7 (NRM)", MainWindow._kept_blocks_notice(window))
        self.assertNotIn("Check", MainWindow._kept_blocks_notice(window))
        MainWindow.note_large_jumps(window, "S9", (("NRM", "X jumped 45.587, 0.85% of the moment"),))
        self.assertIn("Check, accepted with a large SQUID jump: S9 (NRM, X jumped 45.587, 0.85% of the moment).",
                      MainWindow._kept_blocks_notice(window))

    def test_backend_failure_in_the_last_attempt_still_stops(self) -> None:
        backend = _RejectingBackend(recover=True)
        read = backend.read_squid

        def fail_last():
            if backend.reads == 2:
                raise ObservationIntegrityError("replies disagree")
            return read()
        backend.read_squid = fail_last

        errors, finished = self._run(backend)

        self.assertEqual(finished, [True])
        self.assertTrue(any("SQUID read error" in message for message in errors), errors)
        self.assertEqual(backend.recover_calls, 2)
        self.assertEqual(backend.reads, 2)
        self.assertFalse((self.tmp / "REJ01").exists())
        self.assertFalse((self.tmp / "REJ01.rmg").exists())
        self.assertFalse((self.tmp / "measurements.txt").exists())
        self.assertEqual(list(self.tmp.glob(".rapidpy-pending*")), [])
        self.assertEqual(backend.safe_state_calls, 1)

    def test_no_recovery_hook_fails_on_the_first_rejected_block(self) -> None:
        backend = _RejectingBackend(recover=False)

        errors, finished = self._run(backend)

        self.assertEqual(finished, [True])
        self.assertEqual(backend.reads, 1)
        self.assertEqual(backend.recover_calls, 0)
        self.assertTrue(any("bracketing zeros" in message for message in errors), errors)
        self.assertFalse((self.tmp / "REJ01").exists())

    def test_rejected_run_still_writes_evidence_artifacts(self) -> None:
        backend = _RejectingBackend(recover=False)

        self._run(backend)

        summary = json.loads((self.tmp / "workflow_summary.json").read_text(encoding="utf-8"))
        self.assertTrue(summary["aborted"])
        index = json.loads((self.tmp / "artifact_index.json").read_text(encoding="utf-8"))
        self.assertTrue(index["aborted"])
        self.assertEqual(index["published_paths"], {})


class _ScatterBackend(_RejectingBackend):
    """Steady zeros. The four positions of each block agree, or scatter widely."""

    def __init__(self, scattered, *, size=1.0) -> None:
        super().__init__(recover=True)
        self.scattered, self.size = list(scattered), size

    def read_squid(self) -> BracketedMeasurementBlock:
        wide = self.scattered[min(self.reads, len(self.scattered) - 1)]
        self.reads += 1
        x = self.size
        off = x if wide else 0.0  # fixed in the instrument, so it turns against the specimen
        return BracketedMeasurementBlock(
            zero_before=(0.0, 0.0, 0.0), zero_after=(0.0, 0.0, 0.0),
            positions=((x, off, x), (0.0, x + off, x), (-x, off, x), (0.0, -x + off, x)),
            audit=BlockAudit(block_id=f"block-{self.reads}", holder_record_id="holder@t0"),
        )


class CsdLimitTests(unittest.TestCase):
    def _run(self, backend, **options):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        worker = MeasurementWorker(meta=_meta("CSD01"), labels=["NRM"], output_dir=Path(folder.name),
                                   backend=backend, operator="opr", **options)
        errors, finished, warnings = [], [], []
        self.notes = []
        worker.squid_note.connect(self.notes.append)
        worker.error_occurred.connect(errors.append)
        worker.run_finished.connect(finished.append)
        worker.preflight_warning.connect(warnings.append)
        worker.run()
        self.assertEqual((errors, finished), ([], [False]))
        summary = json.loads((Path(folder.name) / "workflow_summary.json").read_text(encoding="utf-8"))
        return worker, "\n".join(warnings), json.dumps(summary)

    def test_last_of_three_scattered_blocks_is_kept_and_marked(self) -> None:
        backend = _ScatterBackend([True])
        worker, warnings, summary = self._run(backend)

        self.assertEqual((backend.reads, backend.recover_calls), (3, 0))
        self.assertEqual([label for label, _csd in worker.high_csd], ["NRM"])
        self.assertGreater(worker.high_csd[0][1], 8.0)
        self.assertEqual([note.split(", CSD")[0] for note in self.notes], [
            "NRM: SQUID block repeated (try 2 of 3)", "NRM: SQUID block repeated (try 3 of 3)",
            "NRM: kept SQUID try 3 of 3 although it failed"])
        self.assertIn("over the limit of 8", self.notes[-1])
        self.assertIn("over the 8° limit", warnings)
        self.assertEqual(worker.kept_rejections, [])
        self.assertIn('"steps_over_csd_limit": [{', summary)

    def test_a_good_second_block_is_saved_without_a_mark(self) -> None:
        backend = _ScatterBackend([True, False])
        worker, _warnings, summary = self._run(backend)
        self.assertEqual((backend.reads, worker.high_csd), (2, []))
        self.assertIn('"csd_repeats": [{', summary)

    def test_the_limit_is_the_users(self) -> None:
        backend = _ScatterBackend([True])
        worker, _warnings, _summary = self._run(backend, csd_limit_deg=179.0)
        self.assertEqual((backend.reads, worker.high_csd), (1, []))

    def test_a_very_weak_sample_is_marked_but_not_repeated(self) -> None:
        backend = _ScatterBackend([True], size=1e-4)
        block = backend.read_squid()
        backend.reads = 0
        self.assertLess(reduce_bracketed_measurement(block).moment_magnitude_emu, 2e-8)
        worker, _warnings, _summary = self._run(backend)
        self.assertEqual((backend.reads, len(worker.high_csd)), (1, 1))

    def test_a_strong_sample_is_repeated_as_in_vb6(self) -> None:
        backend = _ScatterBackend([True, False], size=1e4)
        self._run(backend)
        self.assertEqual(backend.reads, 2)

    def test_queue_end_message_names_samples_over_the_limit(self) -> None:
        from rapid_main.app import MainWindow

        window = SimpleNamespace()
        self.assertEqual(MainWindow._high_csd_notice(window), "")
        MainWindow.note_high_csd(window, "S7", (("NRM", 12.34),))
        MainWindow.note_high_csd(window, "S8", ())
        self.assertEqual(MainWindow._high_csd_notice(window), " Check, CSD over the limit: S7 (NRM) 12.3°.")
        for index in range(20):
            MainWindow.note_high_csd(window, f"W{index}", (("NRM", 30.0),))
        self.assertIn("and 11 more", MainWindow._high_csd_notice(window))


class SpecimenMetadataTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_reads_the_existing_specimen_header(self) -> None:
        with MeasurementBundleWriter(self.tmp, _meta("HDR01")) as writer:
            writer.append_step(_step("NRM"))

        resolution = resolve_specimen_meta("HDR01", sample_dir=self.tmp)

        self.assertEqual(resolution.source, "specimen-header")
        self.assertEqual(resolution.meta.name, "HDR01")
        self.assertEqual(resolution.meta.comment, "test specimen")
        self.assertAlmostEqual(resolution.meta.volume, 10.5)

    def test_falls_back_to_the_sample_index_registry(self) -> None:
        registrations = SampleIndexRegistrations(
            [
                SampleIndexRegistration(
                    specimen_name="REG01",
                    sample_set="SET-A",
                    location="Iceland",
                    formation="Basalt",
                    depth_cm="42",
                    order=1,
                )
            ]
        )

        resolution = resolve_specimen_meta("REG01", registrations=registrations)

        self.assertEqual(resolution.source, "sample-index")
        self.assertEqual(resolution.meta.site, "Basalt")
        self.assertEqual(resolution.meta.location, "Iceland")
        self.assertEqual(resolution.meta.sample, "REG01")
        self.assertIn("depth 42 cm", resolution.meta.comment)

    def test_reports_defaulted_fields_when_nothing_is_known(self) -> None:
        resolution = resolve_specimen_meta("BLANK01")

        self.assertEqual(resolution.source, "defaults")
        self.assertEqual(resolution.meta.sample, "BLANK01")
        self.assertIn("site", resolution.defaulted_fields)
        self.assertIn("location", resolution.defaulted_fields)
        self.assertIn("volume", resolution.defaulted_fields)
        self.assertFalse(resolution.complete)


if __name__ == "__main__":
    unittest.main(verbosity=2)
