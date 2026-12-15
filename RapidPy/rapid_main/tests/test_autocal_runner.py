from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from rapid_main.autocal import (
    Activity, AttemptStatus, CalibrationPreconditionError, CalibrationService, MeterChoice,
    MeterInfo, MeterRange, Mode, MountConfirmation, PeakMode, PreconditionCode, ProcedureId,
    Quality, RunState, StationSnapshot, SweepRequest,
)
from rapid_main.autocal.af import canonical_json
from rapid_main.autocal.evidence import Journal, parse_json, read_object, sync_write, write_object
from rapid_main.autocal.meter import DetectedUsbMeter, MeterQualification, open_peak_meter
from rapid_main.config import AppConfig
from rapid_main.autocal.simulation import SimulatedPeakMeter, SimulatedSafety, SimulatedStation, VirtualClock
from rapid_main.autocal.station import ThermalGuard
from rapidpy_common import af_history
from rapidpy_common.adwin_af import AdwinBoardConfig
from rapidpy_common.gaussmeter import GaussmeterReading, GaussmeterTimeoutError

from test_autocal_af import configured, curve_request


class FakeLiveStation(SimulatedStation):
    """Native-shaped proofs for policy tests, backed only by in-memory fakes."""

    thermal = object()
    temperature = None

    def field_off(self):
        return {**super().field_off(), "simulated": False}

    def _cleanup(self, before_finish):
        return super()._cleanup(lambda record: before_finish(
            SimulatedSafety(record.treatment_id.replace("simulation-", "station-"), record.safe_state_confirmed,
                            record.cleanup_error, simulated=False)))

    def temperature_c(self):
        return self.temperature


class EvidencePathTests(unittest.TestCase):
    def test_reports_replace_atomically_past_the_windows_path_limit(self):
        with TemporaryDirectory() as temporary:
            folder = Path(temporary)
            # The report fits the limit; its longer temporary name does not.
            path = folder / ("r" * max(20, 235 - len(str(folder)))) / "report.json"
            path.parent.mkdir()
            self.assertLess(len(str(path)), 260)
            self.assertGreater(len(str(path)) + 38, 260)
            for value in (1, 2):
                write_object(path, {"value": value})
                self.assertEqual(read_object(path), {"value": value})
            self.assertEqual([item.name for item in path.parent.iterdir()], ["report.json"])


class ServiceFixture(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config_path = Path(temporary.name) / "config.json"
        self.config = configured()
        self.config.save(self.config_path)
        self.clock = VirtualClock()
        self.station = FakeLiveStation()
        self.meters = []
        self.events = []
        self.block = ""
        self.held = None
        self.mode = Mode.LIVE
        self.snapshot_args = {}
        self.make_meter = self.live_meter
        self.service = self.new_service()

    def live_meter(self, **options):
        meter = SimulatedPeakMeter(self.station, clock=self.clock, **options)
        info = replace(meter.qualification.info, backend="usb", model="fixture meter",
                       identity="fixture endpoint", qualification_id="fixture qualification")
        meter.qualification = replace(meter.qualification, info=info)
        return meter

    def snapshot(self):
        return StationSnapshot(self.config, self.mode, self.config.general.operator, "fake station", **self.snapshot_args)

    @contextmanager
    def lease(self, resources, operation, token):
        self.assertEqual(resources, ("measurement", "changer", "af_demag", "gaussmeter"))
        self.assertIsNone(self.held)
        self.held = token
        try:
            yield
        finally:
            self.held = None

    def new_service(self):
        return CalibrationService(self.snapshot, station_factory=lambda _: self.station,
                                  meter_factory=self.meter, pending=self.station.pending, lease=self.lease,
                                  blocker=lambda operation, token: self.block, clock=self.clock,
                                  config_path=self.config_path)

    def meter(self, request, snapshot, probe):
        self.assertIsNotNone(self.held)
        instance = self.make_meter()
        self.meters.append(instance)
        return instance

    def confirmation(self, plan, *, resume=None, probe="fixture", **changes):
        mount = MountConfirmation(self.service.mount_challenge(plan, resume_id=resume), plan.operator,
                                  plan.plan_sha256, "client value", probe, True, True, True)
        return replace(mount, **changes)

    def run_sweep(self, plan=None, *, confirmation=None, cancel=None, resume=None, emit=None):
        plan = plan or self.service.preview(curve_request())
        return self.service.run(plan, confirmation or self.confirmation(plan, resume=resume),
                                cancel=cancel or Event(), emit=emit or self.events.append, resume_id=resume)

    def assert_refused(self, code, func):
        with self.assertRaises(CalibrationPreconditionError) as err:
            func()
        self.assertEqual(err.exception.code, code)


class RunnerTests(ServiceFixture):
    def test_history_pairs_each_firing_with_the_existing_meter_peak(self):
        controller = Mock(board=AdwinBoardConfig())
        original_ramp = self.station.ramp

        def observed_ramp(point, *, cancelled):
            def fire(_request):
                af_history.mark_firing_start(controller)
                return original_ramp(point, cancelled=cancelled)

            return af_history.run_observed(controller, fire, point.ramp.request(), source="rapid_main",
                                           operation="field_calibration")

        def instrumented_meter():
            meter = self.live_meter()
            meter.read_fresh = Mock(wraps=meter.read_fresh)
            return meter

        self.station.ramp = observed_ramp
        self.make_meter = instrumented_meter
        with patch.object(af_history, "_WRITER") as writer:
            report = self.run_sweep()
        self.assertEqual(report.state, RunState.COMPLETE)
        # The sweep reads one setup sample, then baseline and peak per repeat.
        self.assertEqual(self.meters[0].read_fresh.call_count, 1 + 2 * len(report.attempts))
        self.assertEqual(writer.submit.call_count, len(report.attempts))
        for call, attempt in zip(writer.submit.call_args_list, report.attempts):
            metadata = call.args[0].metadata
            self.assertEqual(metadata["run_id"], report.run_id)
            self.assertEqual(metadata["point_index"], attempt.point_index)
            self.assertEqual(metadata["repeat_index"], attempt.repeat_index)
            self.assertEqual(metadata["gaussmeter_peak_mT"], attempt.peak.signed_mT)

    def test_hirst_resets_and_settles_before_each_peak_hold_baseline(self):
        clock = self.clock
        read_delays = []

        class PeakHoldingClient:
            held_mT = 0.

            port = 99

            def connect(self, *, timeout_s):
                self.connected = True

            def disconnect(self):
                pass

            def set_mode(self, mode):
                self.mode = mode

            def set_units(self, units):
                self.units = units

            def set_range(self, index):
                self.index = index

            def raw_settings(self):
                return self.index, self.mode, self.units

            def reset_peak(self):
                self.held_mT = .01
                self.reset_at = clock.monotonic()

            def null(self):
                pass

            def read(self, *, wait_for_new_data, sample_timeout_s):
                read_delays.append(clock.monotonic() - self.reset_at)
                return GaussmeterReading(self.held_mT, self.held_mT / 1000, 0, "mT", "T",
                                         self.mode, "DC Peak", self.index, None)

        client = PeakHoldingClient()
        profile = MeterQualification(
            MeterInfo("gm0", "908A", "fixture Hirst", "1", "fixture DC", PeakMode.DC_PEAK,
                      (MeterRange(2, 30., .001),), False),
            polarity=1, overload_upper_mT=10.,
        )
        self.config.hirst_meter_profile = parse_json(canonical_json(asdict(profile)))
        self.config.hirst_meter_profile.update(serial_port=99, probe_id="fixture")
        self.config.save(self.config_path)
        self.config = AppConfig.load(self.config_path)
        self.service._meter_factory = None
        self.station.on_ramp = lambda point: setattr(client, "held_mT", max(client.held_mT, 10 * point.target_drive_v))
        plan = self.service.preview(curve_request(meter_choice=MeterChoice.HIRST_SERIAL, serial_port=99))
        client_factory = Mock(return_value=client)
        with patch("rapid_main.autocal.service.open_peak_meter",
                   side_effect=lambda *args, **kwargs: open_peak_meter(*args, client_factory=client_factory, **kwargs)):
            report = self.run_sweep(plan)
        client_factory.assert_called_once_with(backend="gm0", port=99, mode=1)
        self.assertEqual(report.state, RunState.COMPLETE, report.error)
        self.assertEqual(len(report.attempts), 9)
        self.assertGreaterEqual(min(read_delays) + 1e-9, 1.)
        self.assertTrue(all(attempt.baseline.signed_mT == .01 for attempt in report.attempts))

    def test_live_meter_requires_named_setting_before_opening_station(self):
        self.service._meter_factory = None
        self.service._station_factory = Mock()
        for request in (curve_request(), curve_request(meter_choice=MeterChoice.HIRST_SERIAL, serial_port=99)):
            with self.subTest(meter=request.meter_choice):
                plan = self.service.preview(request)
                with self.assertRaisesRegex(CalibrationPreconditionError, "hirst_meter_profile") as err:
                    self.run_sweep(plan)
                self.assertEqual(err.exception.code, PreconditionCode.METER_UNQUALIFIED)
        self.service._station_factory.assert_not_called()

    def test_fresh_session_cools_prior_fire_after_restart_and_only_for_its_coil(self):
        cancel = Event()
        fires = []
        self.station.on_ramp = lambda _: fires.append(self.clock.monotonic())

        def stop_on_cooling(event):
            if event.activity == Activity.COOLING:
                cancel.set()

        stopped = self.run_sweep(cancel=cancel, emit=stop_on_cooling)
        self.assertEqual(stopped.state, RunState.CANCELLED)
        self.assertEqual(len(fires), 1)
        self.service = self.new_service()
        self.clock.seconds += 4.
        start = self.clock.monotonic()
        transverse = self.service.preview(curve_request(procedure_id=ProcedureId.AF_CURVE_TRANSVERSE, max_drive_v=.4))
        cancel = Event()
        self.assertEqual(self.run_sweep(transverse, emit=stop_on_cooling, cancel=cancel).state, RunState.CANCELLED)
        self.assertEqual(fires[1], start)

        before_run = len(fires)
        report = self.run_sweep(stopped.plan)
        self.assertEqual(report.state, RunState.COMPLETE)
        self.assertAlmostEqual(fires[before_run], fires[0] + .5 + stopped.plan.cool_max_s)

    def test_new_run_after_recovery_waits_the_full_cooling_interval(self):
        self.station.profile = "recovery_fault"
        failed = self.run_sweep()
        self.assertEqual(failed.state, RunState.RECOVERY_REQUIRED)
        self.station.profile = "clean"
        self.service = self.new_service()
        self.assertTrue(self.service.recover(emit=self.events.append))
        recovered_at = self.clock.monotonic()
        fires = []
        self.station.on_ramp = lambda _: fires.append(self.clock.monotonic())
        self.assertEqual(self.run_sweep().state, RunState.COMPLETE)
        self.assertAlmostEqual(fires[0] - recovered_at, failed.plan.cool_max_s)

    def test_recovery_attempts_both_proofs_with_corrupt_evidence_and_retains_latch(self):
        self.station.profile = "recovery_fault"
        report = self.run_sweep()
        self.assertEqual(report.state, RunState.RECOVERY_REQUIRED)
        self.station.profile = "clean"
        journal = Journal(self.service.root, report.run_id)
        journal.load()
        invalid_attempt = next(row for row in journal.rows if row["kind"] == "attempt_started")
        invalid_attempt["payload"]["attempt_index"] = 0
        invalid_rows = b"\n".join(canonical_json(row) for row in journal.rows) + b"\n"
        for path, corrupt in ((journal.manifest_path, b"invalid evidence\n"),
                              (journal.path, b"invalid evidence\n"), (journal.path, invalid_rows)):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(corrupt)
                off, pose = self.station.off_calls, self.station.pose_calls
                self.assertFalse(self.service.recover(emit=self.events.append))
                self.assertEqual((self.station.off_calls, self.station.pose_calls), (off + 1, pose + 1))
                self.assertIsNotNone(self.station.pending())
                path.write_bytes(original)
        self.assertTrue(self.service.recover(emit=self.events.append))

    def test_each_up_point_rechecks_prediction_before_firing(self):
        plan = self.service.preview(curve_request())

        def predict(_, point):
            if point.index == 2 and self.station.ramps:
                return 9.01
            return 9.0

        with patch.object(self.service._registry, "predict", side_effect=predict):
            report = self.run_sweep(plan)
        self.assertEqual(report.state, RunState.FAILED)
        self.assertIn("UP point 2", report.error)
        self.assertEqual(self.station.ramps, [1, 1, 1])
        self.assertTrue(report.safe_state_confirmed)

    def test_challenge_boundary_and_refusals_make_no_ramps(self):
        plan = self.service.preview(curve_request())
        options = dict(cancel=Event(), emit=self.events.append)
        self.assert_refused(PreconditionCode.CHALLENGE_REQUIRED, lambda: self.service.run(plan, None, **options))
        expired = self.confirmation(plan)
        self.clock.seconds += 300
        self.assert_refused(PreconditionCode.CHALLENGE_EXPIRED, lambda: self.service.run(plan, expired, **options))
        revoked = self.confirmation(plan)
        self.service.revoke_challenge(revoked.challenge_id)
        self.assert_refused(PreconditionCode.CHALLENGE_INVALID, lambda: self.service.run(plan, revoked, **options))
        bad = self.confirmation(plan, cooling_active=False)
        self.assert_refused(PreconditionCode.CONFIRMATION_MISMATCH, lambda: self.service.run(plan, bad, **options))
        valid = self.confirmation(plan)
        self.block = "Fake competing owner"
        self.assert_refused(PreconditionCode.STATION_BUSY, lambda: self.service.run(plan, valid, **options))
        self.block = ""
        self.assertEqual(self.station.ramps, [])
        self.clock.seconds += 299.999
        report = self.service.run(plan, valid, **options)
        self.assertEqual((report.state, report.quality), (RunState.COMPLETE, Quality.PASS))
        self.assertEqual(len(self.station.ramps), 9)
        self.assertTrue(self.meters[-1].closed)
        self.assert_refused(PreconditionCode.CHALLENGE_INVALID, lambda: self.service.run(plan, valid, **options))
        self.assertEqual(self.new_service().inspect(report.run_id), report)
        manifest = report.evidence_path.with_name("manifest.json").read_text(encoding="utf-8")
        self.assertNotIn(valid.challenge_id, manifest)
        self.assertNotIn(valid.confirmed_utc, manifest)

    def test_storage_and_unqualified_usb_block_energization(self):
        plan = self.service.preview(curve_request())
        self.service.root.parent.mkdir()
        self.service.root.write_bytes(b"not a directory")
        self.assert_refused(PreconditionCode.STORAGE_UNAVAILABLE, lambda: self.run_sweep(plan))
        self.service.root.unlink()

        class FakeUsb:
            identity = "FW Bell,5180,ABC,1"

            def connect(self, *, timeout_s):
                pass

            def disconnect(self):
                pass

        self.make_meter = lambda: DetectedUsbMeter(lambda **_: FakeUsb())
        report = self.run_sweep(plan)
        self.assertEqual(report.state, RunState.FAILED)
        self.assertIn("Qualified AF peak mode unavailable", report.error)
        self.assertEqual(self.station.ramps, [])
        self.assertTrue(report.safe_state_confirmed)

        def unsafe_bound_meter():
            meter = SimulatedPeakMeter(self.station, clock=self.clock)
            info = replace(meter.qualification.info, reports_over_range=False)
            meter.qualification = replace(meter.qualification, info=info, overload_upper_mT=11.)
            return meter

        self.make_meter = unsafe_bound_meter
        report = self.run_sweep(plan)
        self.assertIn("independent bound exceeds the field cap", report.error)
        self.assertFalse(self.station.ramps)

    def test_cancel_during_ramp_and_explicit_resume(self):
        cancel = Event()
        self.station.on_ramp = lambda point: cancel.set() if point.index == 3 else None
        report = self.run_sweep(cancel=cancel)
        self.assertEqual((report.state, len(report.points)), (RunState.CANCELLED, 2))
        self.assertEqual(report.attempts[-1].status, AttemptStatus.INTERRUPTED)
        self.assertTrue(report.safe_state_confirmed)
        self.assertTrue(self.meters[-1].closed)
        self.station.on_ramp = None
        self.service = self.new_service()
        self.assertIn(report.run_id, self.service.resumable(report.plan))
        resumed = self.run_sweep(report.plan, resume=report.run_id)
        self.assertEqual(resumed.state, RunState.COMPLETE)
        self.assertEqual(self.station.ramps, [1, 1, 1, 2, 2, 2, 3, 3, 3, 3])
        trials = [item for item in resumed.attempts if item.point_index == 3]
        self.assertEqual([trial.attempt_index for trial in trials], [1, 2, 3, 4])
        self.assertEqual([trial.repeat_index for trial in trials], [1, 1, 2, 3])

    def test_unmatched_start_requires_recovery_and_torn_tail_is_archived(self):
        cancel = Event()
        self.station.on_ramp = lambda point: cancel.set() if point.index == 3 else None
        report = self.run_sweep(cancel=cancel)
        journal = Journal(self.service.root, report.run_id)
        entries = journal.path.read_bytes().splitlines(keepends=True)
        final_start = max(i for i, entry in enumerate(entries)
                          if parse_json(entry)["kind"] == "attempt_started")
        journal.path.write_bytes(b"".join(entries[:final_start + 1]) + b'{"seq":')
        journal.report_path.unlink()
        journal.artifact_path.unlink()
        self.station.pending_operation = {
            "family": "station_diagnostic",
            "plan": {"action": "autocal_af_curve", "run_id": report.run_id, "plan_sha256": report.plan.plan_sha256},
        }
        self.service = self.new_service()
        self.assertEqual(self.service.inspect(report.run_id).attempts[-1].status, AttemptStatus.INTERRUPTED)
        self.assertEqual(self.service.resumable(report.plan), ())
        self.assert_refused(PreconditionCode.RECOVERY_REQUIRED, lambda: self.confirmation(report.plan))
        count = len(self.station.ramps)
        self.assertTrue(self.service.recover(emit=self.events.append))
        self.assertEqual(len(self.station.ramps), count)
        self.assertEqual(len(tuple(journal.folder.glob("torn-*.jsonl"))), 1)
        self.station.on_ramp = None
        wrong = self.confirmation(report.plan, resume=report.run_id, probe="different")
        self.assert_refused(PreconditionCode.RESUME_INELIGIBLE, lambda: self.run_sweep(
            report.plan, confirmation=wrong, resume=report.run_id))
        resumed = self.run_sweep(report.plan, resume=report.run_id)
        self.assertEqual(resumed.state, RunState.COMPLETE)
        self.assertEqual([a.attempt_index for a in resumed.attempts if a.point_index == 3], [1, 2, 3, 4])

    def test_thermal_and_cleanup_failures(self):
        self.snapshot_args.update(thermal_required=True, thermal_limit_c=40., thermal_max_age_s=1.)
        self.station.temperature = 40.
        report = self.run_sweep()
        self.assertFalse(self.station.ramps)
        self.assertEqual(report.state, RunState.FAILED)
        self.station.temperature = 39.9
        self.station.on_ramp = lambda _: setattr(self.station, "temperature", None)
        report = self.run_sweep()
        self.assertEqual(report.state, RunState.FAILED)
        self.assertEqual(self.station.ramps, [1])
        self.station.temperature = 39.9
        self.station.on_ramp = None
        self.station.profile = "recovery_fault"
        report = self.run_sweep()
        self.assertEqual(report.state, RunState.RECOVERY_REQUIRED)
        self.assertTrue(self.service.station_state().recovery_required)
        self.assertFalse(self.service.recover(emit=self.events.append))
        self.station.profile = "clean"
        self.assertTrue(self.service.recover(emit=self.events.append))

    def test_meter_timeout_resumes_but_over_field_does_not(self):
        class TimeoutMeter(SimulatedPeakMeter):
            def read_fresh(self, **kwargs):
                if self.armed:
                    raise GaussmeterTimeoutError("fake peak timeout")
                return super().read_fresh(**kwargs)

        self.make_meter = lambda: TimeoutMeter(self.station, clock=self.clock)
        report = self.run_sweep()
        self.assertTrue(report.safe_state_confirmed)
        self.assertIn(report.run_id, self.service.resumable(report.plan))
        self.config.af_demag.axial_hardware_field_cap_mT = 1
        self.make_meter = lambda: SimulatedPeakMeter(self.station, clock=self.clock)
        report = self.run_sweep()
        self.assertIn("hardware cap", report.error)
        self.assertNotIn(report.run_id, self.service.resumable(report.plan))

    def test_range_retry_discards_old_batch_and_keeps_attempt_ordinals(self):
        config = configured(active=True)
        af = config.af_demag
        af.axial_calibration = [[.2, 18], [.6, 28]]
        af.axial_min_mT, af.axial_max_mT, af.axial_hardware_field_cap_mT = 18, 28, 40
        self.config = config

        class RangeMeter(SimulatedPeakMeter):
            def read_fresh(self, **kwargs):
                armed = self.armed
                sample = super().read_fresh(**kwargs)
                if armed and self.range_index == 2 and self.station.ramps == [1, 1]:
                    return replace(sample, source_value=27., signed_mT=27.)
                return sample

        self.make_meter = lambda: RangeMeter(self.station, clock=self.clock)
        request = SweepRequest(ProcedureId.AF_VERIFY_AXIAL, MeterChoice.AUTO_USB)
        report = self.run_sweep(self.service.preview(request))
        self.assertEqual(report.state, RunState.COMPLETE)
        self.assertEqual(report.points[0].range_index, 1)
        self.assertAlmostEqual(report.points[0].field_mean_mT, 20)
        trials = [item for item in report.attempts if item.point_index == 1]
        self.assertEqual([trial.repeat_index for trial in trials], [1, 2, 1, 2])
        self.assertEqual(trials[1].status, AttemptStatus.NEAR_RANGE)
        self.make_meter = lambda: SimulatedPeakMeter(self.station, clock=self.clock, profile="saturation")
        report = self.run_sweep()
        self.assertEqual(report.state, RunState.FAILED)
        self.assertEqual(report.attempts[-1].status, AttemptStatus.OVER_RANGE)

    def test_cancel_while_zeroing_and_malformed_baseline_make_no_ramps(self):
        cancel = Event()

        class CancelZero(SimulatedPeakMeter):
            def zero(self, *, wait, cancel):
                cancel.set()
                wait(1., cancel)

        self.make_meter = lambda: CancelZero(self.station, clock=self.clock)
        report = self.run_sweep(cancel=cancel)
        self.assertEqual(report.state, RunState.CANCELLED)
        self.assertTrue(report.safe_state_confirmed)
        self.assertFalse(self.station.ramps)
        self.assertTrue(self.meters[-1].closed)

        class BadBaseline(SimulatedPeakMeter):
            def read_fresh(self, **kwargs):
                return replace(super().read_fresh(**kwargs), source_unit="A/m")

        self.make_meter = lambda: BadBaseline(self.station, clock=self.clock)
        report = self.run_sweep()
        self.assertEqual(report.state, RunState.FAILED)
        self.assertFalse(self.station.ramps)
        self.assertTrue(report.safe_state_confirmed)

    def test_journal_failure_retains_recovery_and_blocks_ramp(self):
        def break_start(path, data, *, mode):
            if path.name == "evidence.jsonl" and b'"kind":"attempt_started"' in data:
                raise OSError("fixture journal failure")
            sync_write(path, data, mode=mode)

        with patch("rapid_main.autocal.evidence.sync_write", side_effect=break_start):
            report = self.run_sweep()
        self.assertEqual(report.state, RunState.RECOVERY_REQUIRED)
        self.assertIn("fixture journal failure", report.error)
        self.assertFalse(self.station.ramps)
        self.assertTrue(self.meters[-1].closed)
        self.assertTrue(self.service.recover(emit=self.events.append))
        self.assertFalse(self.station.ramps)

    def test_guard_returns_only_fresh_temperature(self):
        guard = ThermalGuard(lambda: (39.9, 9.), limit_c=40., max_age_s=1., monotonic=self.clock.monotonic)
        self.clock.seconds = 10.
        self.assertEqual(guard.temperature_c(), 39.9)
        self.clock.seconds = 10.0001
        self.assertIsNone(guard.temperature_c())

    def test_pose_change_and_changed_plan_prevent_next_ramp(self):
        plan = self.service.preview(curve_request())
        mount = self.confirmation(plan)
        self.config.motor_station.lift_counts_per_cm += 1
        self.assert_refused(PreconditionCode.PLAN_CHANGED, lambda: self.run_sweep(plan, confirmation=mount))
        self.assertFalse(self.station.ramps)
        self.station.on_ramp = lambda _: setattr(self.station, "pose", (-999, 0.))
        report = self.run_sweep()
        self.assertEqual(self.station.ramps, [1])
        self.assertEqual(report.state, RunState.FAILED)
        self.assertTrue(report.safe_state_confirmed)

    def test_resume_refuses_changed_meter_range_policy(self):
        cancel = Event()
        self.station.on_ramp = lambda _: cancel.set()
        report = self.run_sweep(cancel=cancel)
        self.station.on_ramp = None

        def changed_meter():
            meter = SimulatedPeakMeter(self.station, clock=self.clock)
            info = meter.qualification.info
            changed = (*info.ranges[:-1], replace(info.ranges[-1], resolution_mT=.002))
            meter.qualification = replace(meter.qualification, info=replace(info, ranges=changed))
            return meter

        self.make_meter = changed_meter
        resumed = self.run_sweep(report.plan, resume=report.run_id)
        self.assertEqual(resumed.state, RunState.FAILED)
        self.assertIn("range policy changed", resumed.error)
        self.assertEqual(self.station.ramps, [1])

    def test_simulation_never_uses_native_providers(self):
        self.mode = Mode.SIMULATED
        with patch.object(self.service, "_station_factory", side_effect=AssertionError("native station")), patch.object(
                self.service, "_pending", side_effect=AssertionError("native latch")), patch.object(
                self.service, "_meter_factory", side_effect=AssertionError("native meter")):
            report = self.run_sweep()
        self.assertEqual((report.state, report.plan.mode), (RunState.COMPLETE, Mode.SIMULATED))
        self.assertFalse(self.station.ramps)
        self.assertTrue(parse_json(report.artifact_path.read_bytes())["simulated"])
