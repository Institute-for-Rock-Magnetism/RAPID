"""Exercise passive producers, field and sensor fidelity, and epoch isolation."""
from dataclasses import FrozenInstanceError
from itertools import count
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from rapid_main.af_treatment import plan_calibrated_af_ramp
from rapid_main.diagnostic_services import (
    AfDemagBackendAdapter, DCMotorNoCommBackend, read_vacuum_snapshot,
)
from rapid_main.hardware_contracts import NoCommBackend
from rapid_main.instrument_monitor import InstrumentMonitor
from rapid_main.squid_transport import RawSquidTransport, SquidTransportConfig
from rapid_main.twin import field_view, render_state
from rapid_main.twin.model import (
    AlarmCode, Axis, FieldKind, FieldPhase, Mode, MotionPhase, Source, SquidEventKind, SquidReading, ValueKind,
)
from rapid_main.twin.physics import emu_to_ampere_m2, pickup_curve
from rapid_main.twin.producers import MotorFeedObserver
from rapidpy_common.hardware import MotorAxisConfig

from tests.acquisition_fakes import FakeRawSquidClient
from tests.af_fakes import configured_af, confirmed_relay_wiring
from tests.test_acquisition import _build_service, _stable_observations
from tests import test_pulse_circuit as pulse_fixtures
from tests import test_queue_hardware_backend as backend_fixtures
from tests.test_twin_transparency import arm_run, held_ingress, motor_run, new_feed, new_store, susceptibility_run


class TwinFeedTests(unittest.TestCase):
    def setUp(self):
        self.store = new_store()
        self.time = count(1)
        self.feed_clock = lambda: next(self.time) / 1000

    def feed(self, source, *, session=None):
        return new_feed(self.store, source, session=session, now=self.feed_clock)

    def test_parsed_motor_samples_targets_limits_and_reference(self):
        feed = self.feed(Source.MOTOR)
        motor_run(feed)
        track = next(track for track in self.store.snapshot().axes if track.axis is Axis.LIFT)
        self.assertEqual(track.last.position_raw, -800)
        self.assertIs(track.last.phase, MotionPhase.STOPPED)
        self.assertIsNone(track.intent)
        observer = MotorFeedObserver(feed)
        lift = MotorAxisConfig("Up/Down", 3, 16)
        observer("position", lift, -800)
        observer("request", lift, -25, True, 400, 12345)
        track = self.store.snapshot().axes[tuple(Axis).index(Axis.LIFT)]
        self.assertEqual((track.intent.start_raw, track.intent.target_raw, track.intent.acceleration_native),
                         (-800, -825, 12345))
        observer("halt_requested", lift)
        track = self.store.snapshot().axes[tuple(Axis).index(Axis.LIFT)]
        self.assertIs(track.intent.phase, MotionPhase.HALT_REQUESTED)
        observer("limits", lift, (0, 1), "lower limit")
        codes = {alarm.code for alarm in render_state(self.store.snapshot(), now_s=self.feed_clock()).alarms}
        self.assertIn(AlarmCode.MOTION_LIMIT, codes)
        observer("reference_reset", lift, 0)
        track = self.store.snapshot().axes[tuple(Axis).index(Axis.LIFT)]
        self.assertEqual(track.last.position_raw, 0)
        self.assertIsNone(track.previous)
        self.assertIsNone(track.intent)

    def test_native_backend_can_attach_to_existing_bracketed_owner_and_detach(self):
        fixture = backend_fixtures.QueueBackendHolderCommandTests()
        fixture.setUp()
        try:
            backend = fixture._backend()
            backend.holder(0)
            self.assertIsNone(self.store.snapshot().squid)
            backend.set_twin_feeds({Source.SQUID: self.feed(Source.SQUID)})
            backend.holder(0)
            observed = self.store.snapshot()
            self.assertIsNotNone(observed.squid)
            self.assertTrue(observed.squid_events)
            backend.set_twin_feeds(None)
            backend.holder(0)
            self.assertIs(self.store.snapshot(), observed)
        finally:
            fixture.tearDown()

    def test_exact_monitor_moment_and_raw_sq_read_does_not_replace_it(self):
        monitor = InstrumentMonitor()
        feed = self.feed(Source.SQUID)
        service, *_ = _build_service(observation_sink=monitor.observation)
        service._twin_feed = feed
        acquisition = service.acquire()
        reading = self.store.snapshot().squid
        legacy = monitor.snapshot()[0][1]
        self.assertEqual(reading.moment_emu, legacy.moment_emu)
        self.assertEqual(reading.dvm_v, legacy.volts)
        self.assertEqual(reading.lift_raw, acquisition.block.observations[-1].vertical_position)
        native = FakeRawSquidClient([_stable_observations()[1]])
        raw = RawSquidTransport(native, config=SquidTransportConfig(port="FAKE"), twin_feed=feed)
        raw.set_range("A", "1")
        raw.clear_and_reset_counters()
        latch = raw.latch()
        reply = raw.read_axis("Y")
        snapshot = self.store.snapshot()
        self.assertIs(snapshot.squid, reading)
        self.assertIsNone(snapshot.squid_raw.moment_emu)
        self.assertEqual((snapshot.squid_raw.latch_id, snapshot.squid_raw.axis, snapshot.squid_raw.axis_dvm_v),
                         (latch.latch_id, "Y", reply.dvm))
        self.assertEqual([event.kind for event in snapshot.squid_events],
                         [SquidEventKind.RANGE, SquidEventKind.RESET, SquidEventKind.LATCH])
        self.assertNotIn(AlarmCode.SQUID_DISCONTINUITY,
                         [alarm.code for alarm in render_state(snapshot, now_s=self.feed_clock()).alarms])

    def test_af_adapter_ramp_uses_effective_request_and_separates_off_proofs(self):
        self.enterContext(confirmed_relay_wiring())
        cfg = configured_af()
        board = Mock()
        board.test_version.return_value = 91
        board.run_ramp.return_value = SimpleNamespace(
            out_count=0, in_count=1, up_count=2, down_start=3, monitor_peak_v=.72, ramp_peak_v=.48, adc_peak_v=None,
            down_slope_vps=.5, timestep_s=.001, points_per_period=100.,
        )
        board.set_af_relays.return_value = 0
        adapter = AfDemagBackendAdapter(cfg, controller=board)
        adapter.set_twin_feed(self.feed(Source.AF))
        for coil, kind in (("axial", FieldKind.AF_AXIAL), ("transverse", FieldKind.AF_TRANSVERSE)):
            requested = plan_calibrated_af_ramp("AF50", 50, coil, cfg)
            adapter.apply_calibrated_af(requested)
            fields = tuple(row for row in self.store.snapshot().fields if row.kind is kind)
            pending, start, result = fields
            ramp = start.ramp
            self.assertEqual((pending.target_mT, ramp.drive_peak_v, ramp.frequency_hz),
                             (50, requested.ramp_peak_v, requested.frequency_hz))
            self.assertIs(start.stamp.kind, ValueKind.MODELLED)
            self.assertEqual({entry.operation_id for entry in fields}, {start.operation_id})
            self.assertIsNone(result.ramp.monitor_peak_v)
            self.assertEqual(result.ramp.monitor_readback_v, .72)
            self.assertEqual(result.ramp.drive_actual_peak_v, .48)
            self.assertEqual(ramp.hold_periods, round(requested.hold_ms * requested.frequency_hz / 1000))
            self.assertEqual(ramp.down_periods, round(requested.ramp_peak_v * requested.frequency_hz /
                                                     requested.slope_down_vps))
            up = ramp.drive_peak_v / ramp.up_v_s
            hold = ramp.hold_periods / ramp.frequency_hz
            down = ramp.down_periods / ramp.frequency_hz
            geo = self.store.snapshot().geometry
            for elapsed, phase in ((up / 2, FieldPhase.UP), (up + hold / 2, FieldPhase.HOLD),
                                   (up + hold + down / 2, FieldPhase.DOWN)):
                view = field_view(fields, geo, lift_z_cm=None, now_s=start.t_started_s + elapsed)
                self.assertIs(view.phase, phase)

        adapter.reset_field()
        relay_only = [row for row in self.store.snapshot().fields if row.relays_off_verified is True]
        self.assertEqual(len(relay_only), 2)
        self.assertTrue(all(row.dac_zero_verified is None and row.output_off_verified is None for row in relay_only))
        adapter.recover_field()
        self.assertEqual(sum(row.output_off_verified is True for row in self.store.snapshot().fields), 2)

        cancelled = lambda: False
        adapter.run_field_calibration_point("axial", .25, cancelled=cancelled)
        board.run_ramp.assert_called_with(board.run_ramp.call_args.args[0], should_cancel=cancelled,
                                          capture_monitor_peak=True, guard=adapter.admit_ramp_guard("axial", 100))
        trial = [row for row in self.store.snapshot().fields if row.ramp and row.ramp.mode == 3][-1]
        self.assertIsNone(trial.target_mT)
        self.assertIsNone(trial.ramp.monitor_target_v)
        self.assertEqual(trial.ramp.monitor_ceiling_v, cfg.axial_monitor_max_v)
        self.assertEqual(trial.ramp.monitor_peak_v, .72)

        board.run_ramp.side_effect = RuntimeError("scripted ramp failure")
        with self.assertRaisesRegex(RuntimeError, "scripted ramp failure"):
            adapter.apply_calibrated_af(requested)
        self.assertIn(AlarmCode.FIELD_FAULT,
                      [alarm.code for alarm in render_state(self.store.snapshot(), now_s=self.feed_clock()).alarms])

    def test_irm_fire_at_load_and_specimen_are_distinct_and_arm_is_requested(self):
        self.enterContext(confirmed_relay_wiring())
        feed = self.feed(Source.IRM)
        fixture = pulse_fixtures.PulseCircuitTests()
        circuit = fixture.circuit([0] * 9 + [.5] * 4 + [0] * 3)
        circuit._twin_feed = feed
        from rapid_main.pulse_irm import plan_pulse_irm
        plan = plan_pulse_irm(50, "axial", fixture.cfg)
        record = circuit.execute(plan, sample_id="S1", run_id="R1", position_for_pulse=lambda: None)
        events = [event for event in self.store.snapshot().fields if event.phase is FieldPhase.FIRE]
        self.assertEqual([row.at_load for row in events], [True, True, False])
        self.assertEqual(events[-1].capacitor_v, 50)
        self.assertTrue(record.safe_state_confirmed)
        all_fields = tuple(row for row in self.store.snapshot().fields if row.kind is FieldKind.IRM)
        load_events = tuple(row for row in all_fields if row.stamp.t_s <= events[0].stamp.t_s)
        self.assertEqual(field_view(load_events, self.store.snapshot().geometry, lift_z_cm=None,
                                    now_s=events[0].stamp.t_s).trace_mT, ())
        specimen_events = tuple(row for row in all_fields if row.stamp.t_s <= events[-1].stamp.t_s)
        view = field_view(specimen_events, self.store.snapshot().geometry, lift_z_cm=None,
                          now_s=events[-1].stamp.t_s)
        self.assertGreater(max(value for _, value in view.trace_mT), 0)
        arm_run(self.feed(Source.ARM))
        bias = [event for event in self.store.snapshot().fields if event.bias_mT == .5]
        self.assertTrue(bias)
        self.assertTrue(all(event.stamp.kind is ValueKind.REQUESTED for event in bias))

    def test_susceptibility_and_vacuum_fidelity(self):
        _, _, record, _ = susceptibility_run(self.feed(Source.SUSCEPTIBILITY))
        susceptibility = self.store.snapshot().susceptibility
        self.assertEqual((susceptibility.scaled_raw, susceptibility.corrected_cgs, susceptibility.reported_units),
                         (record.bridge_scaled_value, record.susceptibility, "CGS"))

        backend = Mock(pressure_telemetry_available=False)
        backend.is_connected.return_value = backend.is_pump_on.return_value = True
        backend.status.return_value = "Command-only controller"
        backend._twin_feed = self.feed(Source.VACUUM)
        observed = read_vacuum_snapshot(backend, warn_threshold=0)
        vacuum = self.store.snapshot().vacuum
        self.assertEqual((vacuum.pump_on, vacuum.pressure_mtorr, vacuum.fault),
                         (observed.pump_on, observed.pressure_mtorr, observed.fault))
        self.assertIs(vacuum.pressure_telemetry_available, False)
        self.assertIsNone(vacuum.valve_connected)
        backend.read_pressure.assert_not_called()

        backend.pressure_telemetry_available = True
        backend.read_pressure.return_value = 9.25
        observed = read_vacuum_snapshot(backend, warn_threshold=5)
        self.assertEqual(self.store.snapshot().vacuum.pressure_mtorr, observed.pressure_mtorr)
        self.assertTrue(self.store.snapshot().vacuum.fault)
        backend.read_pressure.assert_called_once_with()

    def test_pickup_lobes_rotation_and_unit_conversion(self):
        points = pickup_curve((-1., 0., 1.), center_cm=0., radius_cm=2.,
                              moment_emu=(2., 0., 3.), turn_deg=90.)
        self.assertAlmostEqual(points[0][1][1], -2.)
        self.assertAlmostEqual(points[2][1][1], 2.)
        self.assertAlmostEqual(points[1][1][2], 3.)
        self.assertEqual(emu_to_ampere_m2((3., 0., -3.)), (.003, 0., -.003))

    def test_throwing_builder_and_held_ingress_count_drops_without_running_builder(self):
        feed = self.feed(Source.SQUID)
        failing = Mock(side_effect=RuntimeError("builder failed"))
        with held_ingress(self.store):
            self.assertFalse(feed.emit("busy", failing, kind=ValueKind.OBSERVED))
        failing.assert_not_called()
        self.assertFalse(feed.emit("fault", failing, kind=ValueKind.OBSERVED))
        failing.assert_called_once()
        snapshot = self.store.snapshot()
        self.assertEqual((snapshot.revision, snapshot.feed_errors), (0, 2))
        with self.assertRaises(FrozenInstanceError):
            snapshot.revision = 12
        self.assertIn(AlarmCode.FEED_ERROR,
                      [alarm.code for alarm in render_state(snapshot, now_s=self.feed_clock()).alarms])

    def test_drop_counter_remains_bounded_under_contended_ingress(self):
        feed = self.feed(Source.SQUID)
        builder = Mock()
        with held_ingress(self.store):
            for _ in range(65_540):
                feed.emit("busy", builder, kind=ValueKind.OBSERVED)
        builder.assert_not_called()
        self.assertEqual(self.store.snapshot().feed_errors, 65_535)
        self.assertEqual(self.store.snapshot().revision, 0)

    def test_old_worker_completion_cannot_write_into_rebound_epoch(self):
        old_feed = self.feed(Source.SQUID)
        service, transport, *_ = _build_service()
        service._twin_feed = old_feed
        started, release = Event(), Event()
        original = transport.read_axis
        failures = []

        def read(axis):
            started.set()
            if not release.wait(5):
                raise AssertionError("Fake worker release timed out")
            return original(axis)

        def acquire():
            try:
                service.acquire()
            except Exception as exc:
                failures.append(exc)

        transport.read_axis = read
        worker = Thread(target=acquire)
        worker.start()
        try:
            self.assertTrue(started.wait(2))
            geometry = self.store.snapshot().geometry
            self.store.reset(geometry=geometry, mode=Mode.LIVE)
            service._twin_feed = self.feed(Source.SQUID)
            sim = NoCommBackend(twin_feed=self.feed(Source.SIMULATOR))
            sim.read_squid()
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])
        self.assertFalse(old_feed.available)
        self.assertIsNone(self.store.snapshot().squid)
        self.assertEqual(self.store.snapshot().feed_errors, 0)
        service.acquire()
        self.assertIsNotNone(self.store.snapshot().squid)

    def test_simulator_feed_keeps_simulated_provenance(self):
        self.store.reset(geometry=self.store.snapshot().geometry, mode=Mode.SIMULATED)
        feed = self.feed(Source.SIMULATOR)
        backend = NoCommBackend(twin_feed=feed)
        motor = DCMotorNoCommBackend()
        motor.set_twin_feed(feed)
        motor.move_motor("Up/Down", target=-123, speed=10)
        self.assertEqual(self.store.snapshot().axes[0].last.stamp.provenance.name, "SIMULATED")
        self.assertEqual(self.store.snapshot().squid, None)
        self.assertEqual(backend.read_squid(), self.store.snapshot().squid.moment_emu)

