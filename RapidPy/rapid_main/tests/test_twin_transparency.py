"""Compare the original producer outputs with four twin ingress states."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch
from uuid import UUID

from rapid_main.acquisition import MotionOutcome, RecoveryFailedError
from rapid_main.af_treatment import AfTreatmentError, AfTreatmentService, plan_af_treatment
from rapid_main.diagnostic_services import AfDemagBackendAdapter, read_vacuum_snapshot
from rapid_main.config import AppConfig
from rapid_main.hardware_contracts import NoCommBackend
from rapid_main.instrument_monitor import InstrumentMonitor
from rapid_main.magnetometer import FluxCountDiscontinuityError, reduce_bracketed_measurement
from rapid_main.motion_capture import MotionCaptureConfig, MotionCaptureRecorder
from rapid_main.pulse_circuit import PulseCircuitError
from rapid_main.twin import TwinFeed, TwinStore
from rapid_main.twin.model import Mode, Provenance, Source
from rapid_main.twin.producers import MotorFeedObserver
from rapid_main.twin.simulation import make_twin_view
from rapidpy_common.adwin_af import AdwinBoardConfig
from rapidpy_common.hardware import HardwareError, MotorAxisConfig, MotorControllerConfig, MotorSerialClient
from rapidpy_common.squid_stream import PositionSample, SquidReadTiming, SquidStreamSample, SquidTrace

from tests.acquisition_fakes import FakeClock, counts_with_step
from tests.af_fakes import configured_af, confirmed_relay_wiring
from tests.test_acquisition import ARCHIVED_CALIBRATION, _build_service, _stable_observations
from tests import test_af_treatment as af_fixtures
from tests import test_arm_bias as arm_fixtures
from tests import test_pulse_circuit as pulse_fixtures
from tests import test_queue_lift_transfer as queue_fixtures
from tests import test_susceptibility_acquisition as susceptibility_fixtures
from tests.test_queue_table_motion import PositionSerial


def new_feed(store, source, *, session=None, now=None):
    snapshot = store.snapshot()
    clock = count(1)
    return TwinFeed(store, epoch=snapshot.epoch, source=source, source_session=session or source.name,
                    provenance=Provenance[snapshot.mode.name], now=now or (lambda: next(clock) / 1000))


def new_store(mode=Mode.LIVE):
    return TwinStore(make_twin_view().snapshot.geometry, mode)


@contextmanager
def held_ingress(store):
    acquired, release, expired = Event(), Event(), Event()

    def hold():
        with store._lock:
            acquired.set()
            if not release.wait(12):
                expired.set()

    holder = Thread(target=hold)
    holder.start()
    try:
        if not acquired.wait(2):
            raise AssertionError("Fake ingress lock was not acquired")
        yield
        if expired.is_set():
            raise AssertionError("Producer waited for twin ingress")
    finally:
        release.set()
        holder.join(2)


def motor_run(feed, *, stalls=False):
    clock = FakeClock(tick_s=0)
    traffic = []

    class Wire(PositionSerial):
        def write(self, payload):
            traffic.append(("tx", clock.monotonic(), bytes(payload)))
            super().write(payload)

        def read_until(self, terminator):
            if stalls and self.command == "12 1":
                self.position += 200
            reply = super().read_until(terminator)
            traffic.append(("rx", clock.monotonic(), terminator, reply))
            clock.advance(.001)
            return reply

        def close(self):
            super().close()
            traffic.append(("close", self.port))

    def open_serial(**options):
        traffic.append(("open", options))
        return Wire(**options)

    axis = MotorAxisConfig("Up/Down", 3, 16)
    client = MotorSerialClient(MotorControllerConfig(lift_acceleration=12345))
    client.set_twin_observer(MotorFeedObserver(feed) if feed is not None else None)
    legacy_motion = []
    client.set_position_observer(lambda axis, t_s, pos: legacy_motion.append((axis.motor_id, t_s, pos)))
    time_api = SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep, perf_counter=clock.monotonic)
    with patch("rapidpy_common.hardware.serial.Serial", side_effect=open_serial), \
            patch("rapidpy_common.hardware.time", time_api):
        client.connect("FAKE-MOTOR")
        try:
            start = client.read_position(axis)
            result = client.move_motor(axis, -800, 300, acceleration=987, wait_for_stop=not stalls)
            client.halt(axis)
            try:
                client.wait_for_motor_stop(axis, timeout_s=.16)
                telemetry = client.read_telemetry(axis)
            except HardwareError as exc:
                if not stalls:
                    raise
                telemetry = type(exc), str(exc)
        finally:
            client.disconnect()
    return traffic, clock.slept, legacy_motion, start, result, telemetry


def squid_run(feed, *, fails=False):
    observations = _stable_observations()
    observations[-1] = counts_with_step((0., 0., 0.), ARCHIVED_CALIBRATION, axis=0, steps=3)
    observations += [_stable_observations()[0], *_stable_observations()]
    service, transport, lift, turning, clock = _build_service(observations)
    service._twin_feed = feed
    monitor = InstrumentMonitor()
    service._observation_sink = monitor.observation
    with TemporaryDirectory() as directory:
        path = Path(directory) / "baseline.csv"
        recording = monitor.record(path)
        try:
            rejected = service.acquire()
            try:
                reduce_bracketed_measurement(rejected.block)
            except FluxCountDiscontinuityError as exc:
                validation = exc.validation
            else:
                raise AssertionError("Fixture must produce a rejected zero pair")
            if fails:
                transport._reset_error = OSError("scripted SQUID reset failure")
            try:
                recovery = service.recover_flux_count_discontinuity(validation)
            except RecoveryFailedError as exc:
                outcome = type(exc), str(exc)
            else:
                accepted = service.acquire()
                outcome = recovery, accepted, reduce_bracketed_measurement(accepted.block)
            cleanup = service.return_to_safe_state()
        finally:
            recording.stop()
            recording.thread.join(2)
        if recording.thread.is_alive() or recording.error:
            raise AssertionError("Baseline writer did not drain")
        csv_bytes = path.read_bytes()
    return (transport.commands, transport.ranges, lift.moves, turning.angles, turning.references,
            clock.slept, rejected, outcome, cleanup, monitor.snapshot()[0][1], csv_bytes)


def capture_run(feed, *, enabled=True):
    geometry = make_twin_view().snapshot.geometry
    timing = SquidReadTiming(interval_s=.05)
    samples = [(1., 2., 3.)] * 130
    trace = SquidTrace("capture", timing, started_monotonic=10., stopped_monotonic=17.,
                       samples=[SquidStreamSample(i, i / 20., 0., xyz, xyz, xyz, True)
                                for i, xyz in enumerate(samples)],
                       positions=[PositionSample(i / 20., -10. * i) for i in range(len(samples))],
                       motion={"segment": "descent"})
    capture = Mock()
    capture.stop.return_value = trace
    recorder = MotionCaptureRecorder(Mock(), MotionCaptureConfig(
        timing=timing, capture_descent=enabled, capture_turns=False, capture_ascent=False,
    ), twin_feed=feed, twin_capture_context=dict(lift_axis=geometry.axes[0], specimen_height_cm=1.,
                                                squid_gain=(2., 3., 4.), range_factor=.1))
    recorder.begin_block("block")
    with patch("rapid_main.motion_capture.BackgroundSquidCapture", return_value=capture) as worker:
        with recorder.segment("descent", "measurement", target=-1300):
            pass
    return worker.call_count, capture.mock_calls, tuple(recorder._traces)


def af_run(feed, *, fails=False):
    fixture = af_fixtures.AfTreatmentTests()
    clock = FakeClock()
    cfg = configured_af()
    controller = fixture.controller()
    controller.board = AdwinBoardConfig.for_station()
    journal = Mock()
    controller.get_data_long = Mock(side_effect=lambda number, start, count: [32768 + 3277, *[32768] * (count - 1)])
    for name in ("boot_board", "set_af_relays", "clear_all_processes", "load_process", "set_fpar",
                 "set_par", "get_par", "get_data_long"):
        journal.attach_mock(getattr(controller, name), name)
    journal.attach_mock(controller._dll, "board")
    controller.test_version = Mock(return_value=91)
    journal.attach_mock(controller.test_version, "probe")

    def read_par(register):
        if register < 0:
            return 0
        if register == 4:
            if fails:
                raise RuntimeError("status read lost")
            return 7
        return 20

    controller.get_par.side_effect = read_par

    def read_fpar(register):
        coil = controller.set_af_relays.call_args.args[0]
        monitor, drive = (.5, .5) if coil == "axial" else (1., 1.25)
        return {4: monitor, 5: drive}.get(register, .5)

    controller.get_fpar = Mock(side_effect=read_fpar)
    journal.attach_mock(controller.get_fpar, "get_fpar")
    relay_word = 0

    def write_relays(word, _device):
        nonlocal relay_word
        relay_word = word
        return 0

    def select_relays(coil, one_chan_on=True):
        masks = {"axial": controller.board.axial_relay_mask, "transverse": controller.board.trans_relay_mask}
        word = masks[coil] if one_chan_on else 0
        controller._dll.Set_Digout(word, controller.board.board_num)
        return word

    controller._dll.Set_Digout.side_effect = write_relays
    controller.set_af_relays.side_effect = select_relays
    controller.get_digout.side_effect = lambda: relay_word
    controller.clear_all_processes.side_effect = lambda: setattr(controller, "_process_running", False)
    backend = AfDemagBackendAdapter(cfg, controller=controller)
    backend.set_twin_feed(feed)
    vertical, turning = Mock(), Mock()
    journal.attach_mock(vertical, "lift")
    journal.attach_mock(turning, "turn")
    outcome = MotionOutcome(0, 0, True)
    vertical.home_to_top.return_value = vertical.move_to.return_value = turning.rotate_to.return_value = outcome
    service = AfTreatmentService(backend, vertical, turning, clock=clock.now, sleep=clock.sleep, twin_feed=feed)
    time_api = SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep)
    with patch("rapid_main.af_treatment.uuid.uuid4", return_value=UUID(int=1)), \
            patch("rapidpy_common.af_history._WRITER"), \
            patch("rapidpy_common.adwin_af.time", time_api):
        try:
            record = service.execute(plan_af_treatment("AF50", cfg, 3000), sample_id="S1", run_id="R1")
            error = None
        except AfTreatmentError as exc:
            record, error = exc.record, (type(exc), str(exc))
    communication = [(event.direction, event.payload, event.detail) for event in backend.communication_events()]
    return journal.mock_calls, clock.slept, record, error, communication


def pulse_run(feed, *, fails=False):
    fixture = pulse_fixtures.PulseCircuitTests()
    circuit = fixture.circuit([0] * 30 if fails else None)
    circuit._twin_feed = feed
    fixture.relays.boot_board.return_value = None
    journal = Mock()
    journal.attach_mock(fixture.daq, "mcc")
    journal.attach_mock(fixture.relays, "relay")
    with patch("rapid_main.pulse_circuit.uuid.uuid4", side_effect=(UUID(int=n) for n in count(1))):
        try:
            record = fixture.run_plan(circuit)
            error = None
        except PulseCircuitError as exc:
            record, error = exc.record, (type(exc), str(exc))
        recovery = circuit.recover_safe_state(sample_id="S1", run_id="R1")
    return journal.mock_calls, fixture.clock.slept, record, error, recovery


def arm_run(feed):
    fixture = arm_fixtures.ArmBiasTests()
    adapter = fixture.adapter()
    adapter._twin_feed = feed
    adapter.set_bias_mT(.5)
    adapter.clear_bias()
    return fixture.controller.mock_calls, fixture.clock.slept, fixture.journal


def susceptibility_run(feed, *, fails=False):
    fixture = susceptibility_fixtures.SusceptibilityAcquisitionTests()
    bridge = susceptibility_fixtures._Bridge(fail_measure=fails)
    motion = susceptibility_fixtures._Motion()
    service = fixture._service(bridge, motion, twin_feed=feed)
    try:
        record = service.acquire(sample_id="S1", is_holder=False, holder_scaled_value=2.5,
                                 holder_evidence_id="holder-1")
        error = None
    except susceptibility_fixtures.SusceptibilityAcquisitionError as exc:
        record, error = exc.record, (type(exc), str(exc))
    return bridge.calls, motion.calls, record, error


class _QueueScenario(queue_fixtures.QueueLiftFixture, unittest.TestCase):
    # Invoked inside the paired run so the serial replacements stay in scope.
    def run_transfer(self, feeds):
        try:
            self.setUp()
            self.motor.set_twin_observer(MotorFeedObserver(feeds[Source.MOTOR]) if feeds else None)
            self.table._twin_feed = self.lift._twin_feed = feeds.get(Source.CHANGER)
            self.vacuum.set_twin_feed(feeds.get(Source.VACUUM))
            serials = {port: client._serial for port, client in self.motor._connections.items()}
            self.call("pickup", 1, "S1", file_id="F1")
            with self.session.claim():
                grip = self.outputs(True)
            lifted = self.call("home_loaded")
            supported = self.call("lower_for_dropoff")
            with self.session.claim():
                release = self.outputs(False)
            clear = self.call("clear_after_release")
            status = read_vacuum_snapshot(self.vacuum, warn_threshold=0)
            self.motor.disconnect()
            self.vacuum_serial.close()
            return (tuple((port, serial.kwargs, tuple(serial.writes), serial.is_open)
                          for port, serial in serials.items()),
                    tuple(self.vacuum_serial.writes), self.vacuum_serial.is_open, self.clock.time,
                    tuple(record.to_dict() for record in (grip, lifted, supported, release, clear)),
                    self.context(), status)
        finally:
            self.doCleanups()


class TwinTransparencyTests(unittest.TestCase):
    def assert_transparent(self, run, sources, *, mode=Mode.LIVE):
        expected = run({})
        for condition in ("attached", "faulting", "held"):
            with self.subTest(ingress=condition):
                store = new_store(mode)
                feeds = {source: new_feed(store, source) for source in sources}
                if condition == "faulting":
                    with patch.object(store, "_publish_locked", side_effect=RuntimeError("broken twin")):
                        actual = run(feeds)
                elif condition == "held":
                    with held_ingress(store):
                        actual = run(feeds)
                else:
                    actual = run(feeds)
                self.assertEqual(actual, expected)
                if condition == "attached":
                    self.assertGreater(store.snapshot().revision, 0)
                    self.assertEqual(store.snapshot().feed_errors, 0)
                else:
                    self.assertGreater(store.snapshot().feed_errors, 0)
                    self.assertEqual(store.snapshot().revision, 0)
        return expected

    def test_motor_bytes_polls_sleep_timestamps_and_lifecycle(self):
        traffic, sleeps, legacy, *_ = self.assert_transparent(
            lambda feeds: motor_run(feeds.get(Source.MOTOR)), (Source.MOTOR,))
        writes = [entry[2] for entry in traffic if entry[0] == "tx"]
        self.assertIn(b"@16 134 -800 12345 300 0 0\r\n", writes)
        self.assertEqual(sleeps, [.03] + [.05] * len(legacy))
        self.assertEqual(traffic[-1], ("close", "FAKE-MOTOR"))
        *_, fault = self.assert_transparent(
            lambda feeds: motor_run(feeds.get(Source.MOTOR), stalls=True), (Source.MOTOR,))
        self.assertEqual(fault, (HardwareError, "Timed out waiting for motor Up/Down to stop."))

    def test_bracketed_squid_recovery_cleanup_and_baseline_csv(self):
        for fails in (False, True):
            with self.subTest(reset_failure=fails):
                self.assert_transparent(lambda feeds: squid_run(feeds.get(Source.SQUID), fails=fails), (Source.SQUID,))

    def test_idle_watch_keeps_existing_device_and_simulation_gates(self):
        # Invoke the existing idle callback with a fake owner. No window or
        # application is created, and the only live-mode factory is patched.
        from rapid_main.app import MainWindow
        from tests.acquisition_fakes import FakeRawSquidClient

        def run_idle(feed, *, enabled, simulated):
            journal = Mock()
            raw = FakeRawSquidClient([_stable_observations()[1]])
            backend = Mock(raw_client=raw)
            journal.attach_mock(backend, "device")
            lease = Mock()
            journal.attach_mock(lease, "lease")
            monitor = Mock()
            journal.attach_mock(monitor, "monitor")
            settings = AppConfig()
            settings.general.nocomm = simulated
            owner = SimpleNamespace(
                config=settings, _shutdown_cleanup_requested=False,
                _has_active_automation=lambda: False, _owned_dialog_leases={},
                _idle_squid_thread=None, _instrument_monitor=monitor, _idle_squid_connection=None,
                _squid_backend=NoCommBackend(twin_feed=feed),
                _instrument_panel=SimpleNamespace(idle_watch=SimpleNamespace(isChecked=lambda: enabled)),
                acquire_device=Mock(return_value=lease),
            )
            owner._release_idle_squid = lambda native, token: MainWindow._release_idle_squid(owner, native, token)
            with patch("rapid_main.app.install_in_progress", return_value=False), \
                    patch("rapid_main.app.build_squid_backend", return_value=backend) as factory:
                MainWindow._observe_idle_squid(owner)
                if owner._idle_squid_thread is not None:
                    owner._idle_squid_thread.join(2)
                    self.assertFalse(owner._idle_squid_thread.is_alive())
                return factory.call_count, owner.acquire_device.call_args_list, raw.calls, journal.mock_calls

        disabled = run_idle(None, enabled=False, simulated=False)
        self.assertEqual(disabled, (0, [], [], []))
        count_open, leases, calls, events = run_idle(None, enabled=True, simulated=False)
        self.assertEqual(count_open, 1)
        self.assertEqual(leases, [call("squid", "idle_squid_readout", allow_reentrant=False)])
        self.assertEqual(calls, [("latch", ("A", 0.)), *(("read_axis", (axis, 1.)) for axis in "XYZ")])
        self.assertEqual(events[0], call.device.connect_for_acquisition())
        self.assertEqual(events[-2:], [call.device.disconnect(), call.lease.release()])
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                self.assert_transparent(lambda feeds: run_idle(feeds.get(Source.SIMULATOR),
                                                                enabled=enabled, simulated=True),
                                        (Source.SIMULATOR,), mode=Mode.SIMULATED)

    def test_completed_capture_does_not_change_capture_lifecycle_or_trace(self):
        traffic = self.assert_transparent(lambda feeds: capture_run(feeds.get(Source.CAPTURE)), (Source.CAPTURE,))
        self.assertEqual(traffic[0], 1)
        self.assertEqual(traffic[1], [call.start(), call.stop("motion complete")])
        self.assertEqual(capture_run(new_feed(new_store(), Source.CAPTURE), enabled=False), (0, [], ()))

    def test_adwin_registers_and_af_evidence_on_success_and_failure(self):
        self.enterContext(confirmed_relay_wiring())
        for fails in (False, True):
            with self.subTest(ramp_failure=fails):
                traffic, _, record, error, _ = self.assert_transparent(
                    lambda feeds: af_run(feeds.get(Source.AF), fails=fails), (Source.AF,))
                reads = [entry for entry in traffic if entry[0] == "get_data_long"]
                if fails:
                    self.assertEqual(reads, [])
                    self.assertIn("status read lost", error[1])
                else:
                    self.assertIsNone(error)
                    self.assertEqual(reads, [call.get_data_long(31, 1, 18), call.get_data_long(32, 1, 18)] * 3)
                    self.assertEqual(record.completed_passes, 3)

    def test_irm_and_arm_outputs_and_recovery(self):
        self.enterContext(confirmed_relay_wiring())
        for fails in (False, True):
            with self.subTest(charge_failure=fails):
                _, _, record, error, _ = self.assert_transparent(
                    lambda feeds: pulse_run(feeds.get(Source.IRM), fails=fails), (Source.IRM,))
                self.assertEqual(record.fired, not fails)
                if fails:
                    self.assertIn("charge did not stabilize", error[1])
                else:
                    self.assertIsNone(error)
        self.assert_transparent(lambda feeds: arm_run(feeds.get(Source.ARM)), (Source.ARM,))

    def test_bridge_reads_correction_fault_and_cleanup(self):
        for fails in (False, True):
            with self.subTest(bridge_failure=fails):
                self.assert_transparent(lambda feeds: susceptibility_run(feeds.get(Source.SUSCEPTIBILITY), fails=fails),
                                        (Source.SUSCEPTIBILITY,))

    def test_queue_transfer_and_vacuum_bytes_and_persisted_evidence(self):
        def run(feeds):
            epoch = datetime(2026, 10, 2, 12, tzinfo=timezone.utc)
            ticks = count()

            class FixedDatetime(datetime):
                @classmethod
                def now(cls, tz=None):
                    instant = epoch + timedelta(milliseconds=next(ticks))
                    return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

            with patch("rapidpy_common.queue_safety.uuid.uuid4", side_effect=(UUID(int=n) for n in count(1))), \
                    patch("rapid_main.queue_vacuum.datetime", FixedDatetime), \
                    patch("rapid_main.queue_table_motion.datetime", FixedDatetime):
                return _QueueScenario().run_transfer(feeds)

        self.assert_transparent(run, (Source.MOTOR, Source.CHANGER, Source.VACUUM))

