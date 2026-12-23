"""Exercise the guarded controller against an ADwin timer-process fake."""

from contextlib import nullcontext
from dataclasses import asdict, replace
import json
import os
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from rapidpy_common.hardware import HardwareError
from rapidpy_common import af_history
from rapidpy_common.adwin_af import (
    AdwinAFController, AdwinBoardConfig, AdwinCoilLimits, AdwinDenseCaptureRequest, AdwinRampCancelled, AdwinRampRequest,
)
from rapidpy_common.af_readback_guard import (
    AfCommissioningSession, AfReadbackAbort, accepted_guard, commissioning_drive_calibration,
    load_guard_station, simulate_guarded_peak,
)
from rapid_main.config import AppConfig
from rapid_main.diagnostic_services import AfDemagBackendAdapter
from rapid_main.hardware_contracts import QueueHardwareBackend, build_measurement_backend
from tests.af_fakes import configured_af


from rapidpy_common.relay_wiring import RelayWiring


class RampFake:
    def __init__(self, scale, *, nominal_limit=.8):
        self.now = 0.
        self.running = False
        self.relays = 0
        self.polls = 0
        self.drive = 0.
        self.scale = scale
        self.traffic = []
        self.bulk_reads = []
        self.peak_reads = []
        self.fpars = {}
        controller = self.controller = object.__new__(AdwinAFController)
        controller.board = AdwinBoardConfig(wiring=RelayWiring().confirmed_in_tester())
        controller.limits = AdwinCoilLimits(axial_ramp_max=nominal_limit)
        controller._dll = SimpleNamespace(ADB_Start=self.start, ADB_Stop=self.stop)
        controller._raise_if_error = Mock()
        controller.boot_board = lambda: self.traffic.append(("boot",))
        controller.clear_all_processes = lambda: self.traffic.append(("clear",))
        controller.load_process = lambda: self.traffic.append(("load",))
        controller._write_digout = self.set_relays
        controller.get_digout = lambda: self.relays
        controller.set_par = lambda index, value: self.traffic.append(("Par", index, value))
        controller.set_fpar = self.set_fpar
        controller.get_par = self.get_par
        controller.get_fpar = self.get_fpar
        controller._write_dac = lambda channel, value: self.traffic.append(("DAC", channel, value))
        controller.get_data_long = self.get_data

    def set_relays(self, word):
        self.relays = word
        self.traffic.append(("relay", word))

    def set_fpar(self, index, value):
        self.fpars[index] = value
        self.traffic.append(("FPar", index, value))

    def start(self, process, device):
        self.running = True
        self.traffic.append(("start", process, device))
        return 0

    def stop(self, process, device):
        self.running = False
        self.traffic.append(("stop", process, device))
        return 0

    def get_par(self, index):
        self.traffic.append(("read_par", index))
        if index == 4:
            self.polls += 1
            # The nominal peak is independent of the absolute overramp limit.
            # An under-reading board keeps increasing the drive to the latter.
            limit = self.fpars[36] if self.scale < 1 else self.fpars[35]
            step = self.fpars[31] / 10000
            self.drive = min(self.polls * .4, limit + step)
            if self.polls == 3:
                self.running = False
                return 7
            return 2
        if index < 0:
            return int(index == -99 and self.running)
        return {5: 122, 6: 122, 7: 30, 8: 60}[index]

    def get_fpar(self, index):
        self.peak_reads.append(index)
        return {4: self.scale * self.drive, 5: self.drive, 32: 1., 6: .0001, 7: 100.}[index]

    def get_data(self, number, first, count):
        assert not self.running
        self.bulk_reads.append((number, first, count, self.traffic[-1]))
        return [32768] * count

    def sleep(self, duration):
        self.traffic.append(("sleep", duration))
        self.now += duration


class AfReadbackGuardTests(unittest.TestCase):
    request = AdwinRampRequest(1., 1., .5, 100., .5, "axial", ramp_mode=2, hold_ms=100, io_rate_hz=10000.)

    def test_blocked_observer_cannot_delay_guard_or_cancel_polling(self):
        baseline, observed = RampFake(1.), RampFake(1.)
        observer_entered, release_observer, observer_finished = Event(), Event(), Event()
        guard_polled = Mock()

        def observer(*_):
            observer_entered.set()
            release_observer.wait(3)
            observer_finished.set()

        def cancel_after_poll(board):
            if board.polls == 0 and board.running and board is observed:
                self.assertTrue(observer_entered.wait(1))
            return board.polls == 1

        try:
            for board in (baseline, observed):
                board.controller._poll_readback_guard = guard_polled
                with (patch("rapidpy_common.adwin_af.time.sleep", side_effect=board.sleep),
                      patch("rapidpy_common.adwin_af.time.monotonic", side_effect=lambda: board.now),
                      self.assertRaises(AdwinRampCancelled)):
                    board.controller.run_ramp(self.request, should_cancel=lambda: cancel_after_poll(board),
                                              observer=observer if board is observed else None)
            self.assertEqual(observed.traffic, baseline.traffic)
            self.assertEqual(guard_polled.call_count, 2)
            self.assertFalse(observer_finished.is_set())
        finally:
            release_observer.set()

    def test_observer_delivers_ordered_snapshots_and_logs_errors(self):
        board = RampFake(1.)
        received = []
        delivered = Event()

        def observer(event, request, result, captured):
            received.append((event, request, result, captured))
            if event == "start":
                raise RuntimeError("observer failure")
            delivered.set()

        with (patch("rapidpy_common.adwin_af.time.sleep", side_effect=board.sleep),
              self.assertLogs("rapidpy_common.adwin_af", level="ERROR") as logs):
            result = board.controller.run_ramp(self.request, observer=observer)
            self.assertTrue(delivered.wait(1))
        self.assertEqual(received, [("start", self.request, None, False), ("result", self.request, result, False)])
        self.assertIsNot(received[-1][1], self.request)
        self.assertIsNot(received[-1][2], result)
        self.assertIn("observer failure", logs.output[0])

    def run_fake(self, board, *, guard=None, warning=None, capture=True, writer=None, request=None,
                 capture_monitor_peak=False):
        controller = board.controller
        with (patch("rapidpy_common.adwin_af.time.sleep", side_effect=board.sleep),
              patch("rapidpy_common.adwin_af.time.monotonic", side_effect=lambda: board.now),
              patch.object(af_history, "_WRITER", writer or Mock()),
              patch.dict(os.environ, {"RAPID_AF_HISTORY_DISABLED": "0"})):
            return af_history.run_observed(controller, controller.run_ramp, request or self.request, source="rapid_main",
                                           operation="treatment", guard=guard, capture_waveform=capture, warning=warning,
                                           capture_monitor_peak=capture_monitor_peak)

    def test_underreading_aborts_through_verified_safe_field_and_records_cause(self):
        board = RampFake(.6, nominal_limit=5.)
        guard = accepted_guard(asdict(configured_af()), "axial", 100.)
        writer = Mock()
        with self.assertRaisesRegex(AfReadbackAbort, "monitor too low"):
            self.run_fake(board, guard=guard, writer=writer)
        self.assertTrue(board.controller.last_safe_field_recovery["safe_state_confirmed"])
        self.assertEqual(board.relays, 0)
        self.assertEqual(board.bulk_reads, [])
        self.assertEqual([event for event in board.traffic if event[0] == "DAC"], [("DAC", 1, 0.), ("DAC", 2, 0.)] * 2)
        observed = writer.submit.call_args.args[0].metadata
        self.assertEqual(observed["outcome"], "aborted")
        self.assertIn("monitor too low", observed["guard_trip"])

    def test_zero_readback_still_cannot_overdrive_with_plausibility_disabled(self):
        board = RampFake(0., nominal_limit=5.)
        cfg = configured_af(axial_max_mT=80., guard_enabled=False)
        guard = accepted_guard(asdict(cfg), "axial", 100.)
        result = self.run_fake(board, guard=guard)
        self.assertEqual(guard.cap_v, .8)
        self.assertLessEqual(result.ramp_peak_v, guard.cap_v)
        self.assertLess(board.fpars[36], .8)
        self.assertLessEqual(board.fpars[35], board.fpars[36])

    def test_healthy_ramp_keeps_process_registers_and_verifies_relay_switch_over(self):
        board = RampFake(1.)
        guard = accepted_guard(asdict(configured_af()), "axial", 100.)
        self.run_fake(board, guard=guard)
        actual = json.dumps(board.traffic, separators=(",", ":")).encode()
        # Preserve process traffic and timing around the verified relay change and DAC reset.
        expected = (
            b'[["boot"],["DAC",1,0.0],["DAC",2,0.0],["clear"],["sleep",0.3],["load"],["relay",0],["sleep",1.0],'
            b'["read_par",-99],["read_par",-98],["read_par",-97],["read_par",-96],["read_par",-95],'
            b'["read_par",-94],["read_par",-93],["read_par",-92],["read_par",-91],["read_par",-90],'
            b'["relay",3],["sleep",1.0],["FPar",31,1.0],["FPar",32,1.0],'
            b'["FPar",33,0.5],["FPar",34,100.0],["FPar",35,0.5],["FPar",36,0.8],["FPar",37,10.0],'
            b'["Par",31,2],["Par",32,1],["Par",33,1],["Par",34,4000],["Par",35,5],["Par",36,10],'
            b'["Par",37,50],["Par",38,1],["sleep",0.3],["start",1,1],["sleep",0.1],'
            b'["sleep",0.2],["read_par",4],["sleep",0.2],["read_par",4],["sleep",0.2],["read_par",4],'
            b'["sleep",0.3],["sleep",0.2],["read_par",5],["read_par",6],["read_par",7],["read_par",8],'
            b'["clear"],["DAC",1,0.0],["sleep",0.3]]'
        )
        self.assertEqual(actual, expected)
        self.assertEqual(board.bulk_reads, [(31, 1, 120, ("read_par", 8)), (32, 1, 120, ("read_par", 8))])

    def test_calibration_guard_checks_the_same_adc_buffer_retained_by_history(self):
        guard = accepted_guard(asdict(configured_af()), "axial", 100.)
        for mode in (2, 3):
            with self.subTest(mode=mode):
                board, writer = RampFake(1.), Mock()
                request = replace(self.request, ramp_mode=mode)
                # Live firmware telemetry looks healthy. The complete ADC capture is flat.
                with self.assertRaisesRegex(AfReadbackAbort, "monitor too low"):
                    self.run_fake(board, guard=guard, writer=writer, request=request, capture_monitor_peak=True)
                self.assertTrue(board.controller.last_safe_field_recovery["safe_state_confirmed"])
                self.assertEqual([entry[:3] for entry in board.bulk_reads], [(31, 1, 120), (32, 1, 120)])
                observed = writer.submit.call_args.args[0]
                self.assertEqual(len(observed.counts), 120)
                self.assertEqual(observed.metadata["guard_monitor_peak_v"], 0.)

    def test_failed_monitor_buffer_warns_without_failing_firing(self):
        board = RampFake(1.)
        board.controller.get_data_long = Mock(side_effect=OSError("buffer transport failed"))
        writer, warning = Mock(), Mock()
        with self.assertLogs(af_history.__name__, "WARNING"):
            result = self.run_fake(board, guard=accepted_guard(asdict(configured_af()), "axial", 100.),
                                   warning=warning, writer=writer)
        self.assertEqual(result.in_count, 112)
        observed = writer.submit.call_args.args[0].metadata
        self.assertEqual(observed["outcome"], "ok")
        self.assertIn("buffer transport failed", observed["monitor_capture_warning"])
        self.assertEqual(board.traffic[-3:], [("clear",), ("DAC", 1, 0.0), ("sleep", .3)])
        self.assertIn("monitor capture unavailable", warning.call_args_list[0].args[0])

    def test_commissioning_requires_acknowledgement_and_preserves_legacy_traffic(self):
        cfg = configured_af(axial_drive_calibration=[], axial_ramp_max_v=.8)
        board, legacy, writer = RampFake(0.), RampFake(0.), Mock()
        session = AfCommissioningSession()
        guard = accepted_guard(asdict(cfg), "axial", 100., session=session)
        with self.assertRaisesRegex(ValueError, "WARNING  Readback guard in commissioning mode.*axial"):
            self.run_fake(board, guard=guard, writer=writer)
        self.assertEqual(board.traffic, [])
        writer.submit.assert_not_called()

        session.acknowledge()
        self.run_fake(legacy, capture=False)
        self.run_fake(board, guard=guard, writer=writer, capture=False)
        self.assertEqual(json.dumps(board.traffic).encode(), json.dumps(legacy.traffic).encode())
        self.assertEqual(board.peak_reads, legacy.peak_reads)
        self.assertEqual(board.fpars[36], .8)
        self.assertEqual([read[0] for read in board.bulk_reads], [31, 32])
        record = writer.submit.call_args.args[0]
        self.assertEqual(record.metadata["guard_mode"], "commissioning")
        self.assertEqual(record.metadata["outcome"], "ok")
        self.assertEqual(len(record.counts), 120)
        self.assertEqual(len(record.drive_counts), 120)

    def test_commissioning_enforces_station_cap_and_warns_after_baseline(self):
        session = AfCommissioningSession()
        session.acknowledge()
        cfg = configured_af(axial_ramp_max_v=.8)  # 110 Hz lacks an accepted transfer.
        guard = accepted_guard(asdict(cfg), "axial", 110., session=session)
        request = replace(self.request, sine_freq_hz=110.)
        board = RampFake(0., nominal_limit=5.)
        with self.assertRaisesRegex(ValueError, "DAC limit of 0.8 V"):
            self.run_fake(board, guard=guard, request=replace(request, ramp_peak_voltage=.81))
        self.assertEqual(board.traffic, [])
        self.run_fake(RampFake(1., nominal_limit=5.), guard=guard, request=request)
        writer, warning = Mock(), Mock()
        with self.assertLogs(af_history.__name__, "WARNING"):
            self.run_fake(board, guard=guard, request=request, writer=writer, warning=warning)
        self.assertEqual(board.fpars[36], .8)
        self.assertIn("ratio drift", writer.submit.call_args.args[0].metadata["guard_warning"])
        self.assertIn("110 Hz", warning.call_args.args[0])

    def test_main_admission_acknowledges_once_and_leaves_calibrated_guard_active(self):
        cfg = AppConfig(af_demag=configured_af(axial_drive_calibration=[], axial_ramp_max_v=.8))
        cfg.general.nocomm = False
        cfg.motion.sample_top, cfg.motion.sample_bottom = 4000, 1000
        board = RampFake(0.)
        thermal = Mock()
        thermal.cooling.return_value = nullcontext()
        with patch("rapid_main.diagnostic_services._verify_adwin_controller", return_value=1):
            adapter = AfDemagBackendAdapter(cfg.af_demag, controller=board.controller, thermal=thermal)
        queue = object.__new__(QueueHardwareBackend)
        queue._config, queue._af_demag = cfg, adapter
        queue._measurement = Mock()
        with self.assertRaisesRegex(ValueError, "commissioning mode"):
            adapter._run_protected_ramp(self.request)
        thermal.cooling.assert_not_called()
        with patch.multiple(QueueHardwareBackend, has_unresolved_pulse_fault=False, has_unresolved_rotation_fault=False):
            result = queue.validate_treatment_plan(("AFZ50",))
            self.assertFalse(result.ok)
            self.assertIn("commissioning mode", result.blockers[0])
            confirm = Mock(return_value=True)
            self.assertTrue(queue.validate_treatment_plan(("AFZ50", "AFZ60"), confirm_commissioning=confirm).ok)
            confirm.assert_called_once()
            self.assertTrue(queue.validate_treatment_plan(("AFZ50",)).ok)
        self.assertEqual(board.traffic, [])
        writer = Mock()
        with (patch("rapidpy_common.adwin_af.time.sleep", side_effect=board.sleep),
              patch("rapidpy_common.adwin_af.time.monotonic", side_effect=lambda: board.now),
              patch.object(af_history, "_WRITER", writer),
              patch.dict(os.environ, {"RAPID_AF_HISTORY_DISABLED": "1"})):
            # A dead monitor must fail the treatment, with the drive capped at 1.5 times its starting value.
            with self.assertRaisesRegex(HardwareError, "full field was not applied"):
                adapter._run_protected_ramp(self.request)
            self.assertAlmostEqual(board.fpars[36], min(.8, 1.5 * self.request.ramp_peak_voltage))
            board = RampFake(1.)
            board.controller._dac_values, board.controller._dac_revisions = {}, {}
            adapter._controller = board.controller
            board.controller.get_data_long = lambda number, first, count: [
                32768 + round(.5 * 3276.8), *board.get_data(number, first, count)[1:]]
            adapter._run_protected_ramp(self.request)
        self.assertEqual(writer.submit.call_args.args[0].metadata["guard_mode"], "commissioning")
        self.assertEqual([read[0] for read in board.bulk_reads], [31, 32])
        cfg.af_demag.axial_drive_calibration = [[1., 1., 100.], [2., 2., 200.]]
        self.assertEqual(adapter.validate_ramp_guard(self.request).mode, "calibrated")

    def test_commissioning_dense_capture_preserves_full_buffers_and_station_cap(self):
        board = RampFake(1., nominal_limit=5.)
        session = AfCommissioningSession()
        session.acknowledge()
        cfg = configured_af(axial_drive_calibration=[], axial_ramp_max_v=.8)
        guard = accepted_guard(asdict(cfg), "axial", 100., session=session)
        request = AdwinDenseCaptureRequest(100., .5, 10000., .1, 1, 1, active_coil="axial",
                                           ramp_up_slope_vps=1., ramp_down_slope_vps=1.)
        controller = board.controller
        with self.assertRaisesRegex(ValueError, "DAC limit"):
            controller.run_dense_loopback(replace(request, amplitude_v=.81), guard=guard)
        self.assertEqual(board.traffic, [])
        writer = Mock()
        with (patch("rapidpy_common.adwin_af.time.sleep", side_effect=board.sleep),
              patch("rapidpy_common.adwin_af.time.monotonic", side_effect=lambda: board.now),
              patch.object(af_history, "_WRITER", writer)):
            capture = af_history.run_observed(controller, controller.run_dense_loopback, request,
                                              source="af_tuner", operation="dense_capture", guard=guard)
        self.assertEqual(capture.in_count, 112)
        self.assertEqual(board.fpars[36], .8)
        record = writer.submit.call_args.args[0]
        self.assertEqual(record.metadata["guard_mode"], "commissioning")
        self.assertEqual((len(record.counts), len(record.drive_counts)), (120, 120))

    def test_build_reviewable_transfer_from_commissioning_history(self):
        metadata = dict(guard_mode="commissioning", outcome="ok", simulated=False, chain="coil firing", coil="axial",
                        peak_source="adc_samples", drive_peak_source="dac_command_samples", board=1, process=1,
                        process_file="sineout.T91", boot_file="ADwin9.btl", firmware_version=1,
                        ramp_dac_chan=1, monitor_adc_chan=1, axial_relay_mask=3, transverse_relay_mask=5,
                        ramp={"sine_freq_hz": 100.}, drive_peak_v=.2, measured_peak_v=.1)
        higher = dict(metadata, drive_peak_v=.5, measured_peak_v=.25, gaussmeter_peak_mT=-40.)
        self.assertEqual(commissioning_drive_calibration([(higher, None), (metadata, -20.)]),
                         [[.2, .1, 20.], [.5, .25, 40.]])
        with self.assertRaisesRegex(ValueError, "one coil"):
            commissioning_drive_calibration([(metadata, 20.), (dict(higher, transverse_relay_mask=17), None)])

        with self.assertRaisesRegex(ValueError, "one coil"):
            commissioning_drive_calibration([(metadata, 20.), (dict(higher, safe_off_word=6), None)])

    def test_station_and_commissioning_bind_to_relay_masks(self):
        cfg = asdict(configured_af(axial_drive_calibration=[]))
        cfg.update(monitor_adc_chan=1, transverse_relay_mask=17)
        with patch("rapidpy_common.af_readback_guard.station_config_path") as path:
            path.return_value.read_text.return_value = json.dumps({"af_demag": cfg})
            with self.assertRaisesRegex(ValueError, "coil relays must match"):
                load_guard_station(AdwinBoardConfig())
            station = load_guard_station(AdwinBoardConfig(trans_relay_mask=17))
        guard = accepted_guard(station, "axial", 100., session=AfCommissioningSession())
        self.assertEqual(guard.wiring[-2:], (3, 17))

    def test_simulation_uses_transfer_when_available(self):
        cfg = AppConfig(af_demag=configured_af())
        cfg.general.nocomm = True
        cfg.motion.sample_top, cfg.motion.sample_bottom = 4000, 1000
        simulator = build_measurement_backend(cfg)
        simulator.set_demag_step("AFZ50")
        guard = accepted_guard(asdict(cfg.af_demag), "axial", 100.)
        with self.assertRaisesRegex(AfReadbackAbort, "monitor too low"):
            simulate_guarded_peak(guard, .5, monitor_scale=.6)
        cfg.af_demag.axial_drive_calibration = []
        simulator.set_demag_step("AFZ50")
