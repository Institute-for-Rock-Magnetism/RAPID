"""NoComm queue through the real panel, workers and transactional writers."""
import hashlib
from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from rapid_main.app import MainWindow
from rapid_main.data_model import SpecimenMeta
from rapid_main.hardware_contracts import config_fingerprint
from rapid_main.measurement_worker import MeasurementWorker
from rapid_main.offline_profile import offline_profile
from rapid_main.queue_compiler import QueueOptions, QueueSample, compile_queue
from rapid_main.queue_restart import QueueRestartRecovery
from rapidpy_common.adwin_af import AdwinBoardConfig
from rapidpy_common.hardware_safety import HardwareSafetyError
from rapidpy_common.mcc_daq import MccDaq, WRONGDIGCONFIG
from rapidpy_common.relay_wiring import RelayWiring, save_relay_wiring
from tests.offline_window import offline_main_window
from tests.test_queue_lift_transfer import LiftSerial
from tests.test_queue_startup import QueueStartupFixture


def approve_outputs(cfg):
    cfg.output_only_approved = True
    cfg.output_only_approver = 'Bench owner'
    cfg.output_only_date = '2025-01-02'


class NativeTrayFixture(QueueStartupFixture):
    """Real native queue stages with injected serial, ADwin and MCC interfaces."""
    def setUp(self):
        super().setUp()
        self.cfg = self.backend._config
        self.cfg.general.operator = 'Operator'
        self.cfg.pulse_irm.axial_enabled = self.cfg.pulse_irm.transverse_enabled = False
        self.cfg.pulse_irm.relay_board = self.cfg.pulse_irm.irm_relay_bit = -1
        self.backend._pulse_irm = None
        self.af.board = AdwinBoardConfig(wiring=RelayWiring().confirmed_in_tester())
        self.enterContext(patch.dict(os.environ, RAPID_STATION_DATA_DIR=str(self.path.parent)))
        save_relay_wiring(self.af.board.wiring)
        self.cfg.vacuum.warn_threshold = 20
        approve_outputs(self.cfg.vacuum)
        self.outputs_daq, self.writes, self.reads = self.use_mcc_vacuum()
        self.commands.clear()
        self.rows = [QueueSample(f'Tray-{i:02}', 'F1', i, measurement_labels=('NRM',)) for i in range(1, 9)]
        for slot in range(2, 9):
            self.cfg.motor_station.xy_positions[str(slot)] = [9590 - 1010 * slot, -11916]
        self.plan = dict(commands=[asdict(cmd) for cmd in compile_queue(self.rows, QueueOptions(), strict=True)],
                         samples=[asdict(row) for row in self.rows])


class NativeTrayNRMTest(NativeTrayFixture, unittest.TestCase):
    def test_operator_dialog_defaults_no_and_refuses_headless_or_declined_start(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = offline_main_window()
        self.addCleanup(window.deleteLater)
        window.config = self.cfg
        window._measurement_backend = self.backend
        window._vacuum_backend = self.vacuum
        self.backend._backend_errors = []
        buttons = QtWidgets.QMessageBox.StandardButton
        with (patch.object(QtWidgets.QMessageBox, 'critical'),
              patch.object(QtWidgets.QMessageBox, 'question', side_effect=[buttons.Yes, buttons.No]) as ask,
              patch.object(window, 'isVisible', return_value=True)):
            self.assertFalse(window.start_queue_run(self.rows, QueueOptions()))
            ask.assert_not_called()
            with patch.object(QtWidgets.QApplication, 'platformName', return_value='windows'):
                self.assertFalse(window.start_queue_run(self.rows, QueueOptions()))
            self.assertEqual(ask.call_count, 2, window._sb_status.text())
            self.assertIn('pulse IRM supply is off / disconnected', ask.call_args.args[2])
            self.assertEqual(ask.call_args.args[-1], buttons.No)
        self.assertIsNone(self.store.pending())
        self.assertFalse(self.commands or self.writes)

    def test_missing_operator_or_decline_never_opens_a_queue(self):
        with self.assertRaisesRegex(HardwareSafetyError, 'Operator confirmation'):
            self.prepare(plan=self.plan)
        self.assertIsNone(self.store.pending())
        self.assertFalse(self.commands or self.writes)

    def test_field_steps_enabled_pulse_or_irm_wiring_require_cutoff(self):
        confirm = self.enterContext(patch('rapid_main.queue_pulse_prompt.confirm_pulse_off', return_value=True))
        meas = next(row for row in self.plan['commands'] if row['command_type'] == 'Meas')
        for label in ('IRM100', 'AF50', 'ARM100', 'unknown', 'NRM-IRM'):
            with patch.dict(meas, measurement_labels=['NRM', label]), self.assertRaises(HardwareSafetyError):
                self.prepare(plan=self.plan)
        for key, value in [('axial_enabled', True), ('transverse_enabled', True), ('relay_board', 1)]:
            with patch.object(self.cfg.pulse_irm, key, value), self.assertRaisesRegex(HardwareSafetyError, 'pulse cutoff'):
                self.prepare(plan=self.plan)
        self.af.board = AdwinBoardConfig(wiring=RelayWiring(
            ('af_common', 'axial', 'transverse', 'irm', 'unused', 'unused')).confirmed_in_tester())
        with self.assertRaisesRegex(HardwareSafetyError, 'pulse cutoff'):
            self.prepare(plan=self.plan)
        self.af.board = AdwinBoardConfig(wiring=RelayWiring())
        with self.assertRaisesRegex(RuntimeError, 'not confirmed'):
            self.prepare(plan=self.plan)
        confirm.assert_not_called()
        self.assertFalse(self.commands or self.writes)

    def test_three_axis_nrm_labels_still_require_fresh_confirmation(self):
        plan = dict(commands=[dict(command_type='Meas', measurement_labels=['NRM-X', 'NRM-Y', 'NRM-Z'])])
        with self.assertRaisesRegex(HardwareSafetyError, 'Operator confirmation'):
            self.prepare(plan=plan)

    def test_positive_threshold_needs_complete_approval_and_verified_outputs(self):
        for key, value in [('output_only_approved', False), ('output_only_approved', 'true'),
                           ('output_only_approver', ' '), ('output_only_date', '2025-02-29')]:
            with patch.object(self.vacuum._cfg, key, value), self.assertRaisesRegex(HardwareSafetyError, 'pressure telemetry'):
                self.vacuum.queue_station_binding()
        with patch('rapid_main.queue_pulse_prompt.confirm_pulse_off', return_value=True):
            self.prepare(plan=self.plan)
        with patch.object(self.outputs_daq, 'digital_input', return_value=1):
            worker = self.command(self.backend.start_queue_lifetime)
        self.assertFalse(worker.ok)
        self.assertEqual(self.store.pending()['stage']['family'], 'vacuum')

    def test_af_relay_failure_blocks_motion_and_recovery_checks_original_confirmation(self):
        with patch('rapid_main.queue_pulse_prompt.confirm_pulse_off', return_value=True):
            startup = self.prepare(plan=self.plan)
        with patch.object(self.dll, 'Get_Digout', return_value=7):
            worker = self.command(self.backend.start_queue_lifetime)
        self.assertFalse(worker.ok)
        state = self.store.pending()
        self.assertEqual(state['stage']['family'], 'field_outputs')
        self.assertFalse(state['stage']['record']['safe_state_confirmed'])
        self.assertFalse(self.writes)
        startup.session.release()
        self.backend._safety_store = self.store
        self.backend._queue_startup = self.backend._queue_instruments = None
        recovery = QueueRestartRecovery(self.backend, self.vacuum, state, operator='Recovery operator')
        self.addCleanup(recovery.release)
        recovery.run()
        record = self.store.pending()['stage']['record']
        self.assertTrue(record['af']['safe_state_confirmed'])
        self.assertTrue(record['arm']['safe_state_confirmed'])
        self.assertIsNone(record['pulse'])
        self.assertFalse(self.writes)

    def test_eight_native_pickups_and_simulated_publications(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        window = offline_main_window()
        self.addCleanup(window.deleteLater)
        window.config = self.cfg
        with (patch.object(window, 'isVisible', return_value=True),
              patch.object(QtWidgets.QApplication, 'platformName', return_value='windows'),
              patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.StandardButton.Yes) as ask):
            startup = self.prepare(plan=self.plan, operator_window=window)
        ask.assert_called_once()
        window._queue_native_session = startup.session
        state = self.store.read()
        evidence = state['plan']['startup']['pulse_irm_confirmation']
        self.assertEqual(evidence['reason'], 'NRM-only, pulse IRM disabled')
        self.assertEqual(evidence['config_hash'], config_fingerprint(self.cfg))
        self.assertEqual(evidence['operator'], 'Operator')
        self.assertTrue(evidence['timestamp_iso'].endswith('+00:00'))
        self.assertEqual(evidence['queue_run_id'], state['run_id'])
        self.assertEqual(state['profile']['stage_profiles']['vacuum']['output_only_approval'],
                         self.cfg.vacuum.output_only_approval())

        def run(action):
            worker = self.command(action)
            self.assertTrue(worker.ok, worker.error)

        with self.arm_xy_edges():
            run(self.backend.start_queue_lifetime)
        for row in self.rows:
            run(lambda: self.backend.load_queue_specimen(row.hole, row.sample_name, file_id=row.file_id))
            self.assertTrue(self.vacuum.is_valve_connected())
            folder = self.path.parent / row.sample_name
            measurement = MeasurementWorker(SpecimenMeta(row.sample_name), ['NRM'], folder,
                operator='Operator', run_id=row.sample_name, pulse_irm_confirmation=window.queue_pulse_confirmation())
            measurement.run()
            for name in ('provenance.json', 'workflow_summary.json'):
                saved = json.loads((folder / 'SIMULATED' / name).read_bytes())
                self.assertEqual(saved['pulse_irm_confirmation'], evidence)
                self.assertTrue(saved['simulated'])
            run(self.backend.return_queue_specimen)
        run(self.backend.finish_queue_lifetime)
        self.assertIsNone(self.store.pending())
        self.assertEqual(self.writes.count((1, 6, True)), 8)
        self.assertEqual(self.reads, [(port, bit) for port, bit, _ in self.writes])
        self.assertIn(('relays', 0), self.commands)
        self.assertIn(('bit_read', self.arm.cfg.arm_gate_bit), self.commands)
        self.assertFalse(any(command[0] == 'capacitor_read' for command in self.commands))
        startup.session.release()
        window._queue_native_session = None
        with self.assertRaisesRegex(HardwareSafetyError, 'Operator confirmation'):
            self.prepare(plan=self.plan, run_id='fresh')


class Usb234Dll:
    """A USB-234 that, like some MCC boards, won't read back a bit set to output."""
    def __init__(self):
        self.outputs, self.reads = 0, []

    def cbGetBoardName(self, board, name):
        name.value = b'USB-234'
        return 0

    def cbDConfigBit(self, board, port, bit, direction):
        return 0

    def cbDBitOut(self, board, port, bit, value):
        self.outputs = self.outputs & ~(1 << bit) | value << bit
        return 0

    def cbDBitIn(self, board, port, bit, value):
        return WRONGDIGCONFIG

    def cbGetConfig(self, info, board, device, item, value):
        self.reads.append((info, device, item))
        value._obj.value = self.outputs
        return 0


class BenchRehearsalTest(NativeTrayFixture, unittest.TestCase):
    """One NRM sample with the misses, jitter and readback seen on the station."""
    cup_floor = False

    def setUp(self):
        test = self
        write, read = LiftSerial.write, LiftSerial.read_until

        def bench_write(serial, payload):
            write(serial, payload)
            words = serial.command.split()
            if words[0] == '134':
                target = int(words[1])
                if serial.port in ('COM3', 'COM4'):
                    serial.position = target + (-32 if serial.port == 'COM3' else 33)
                elif serial.port == 'COM5' and target == -5000 and test.cup_floor:
                    serial.position = -4935

        def bench_read(serial, terminator):
            if not serial.command.startswith('12 1'):
                return read(serial, terminator)
            serial.jitter = 1 - getattr(serial, 'jitter', 0)
            serial.position += serial.jitter
            try:
                return read(serial, terminator)
            finally:
                serial.position -= serial.jitter

        self.enterContext(patch.object(LiftSerial, 'write', bench_write))
        self.enterContext(patch.object(LiftSerial, 'read_until', bench_read))
        super().setUp()
        self.dll234 = Usb234Dll()
        self.vacuum._mcc_outputs._daq_factory = lambda board: MccDaq(board, dll=self.dll234)
        with patch('rapid_main.queue_pulse_prompt.confirm_pulse_off', return_value=True):
            self.prepare(plan=self.plan)

    def run_command(self, action):
        worker = self.command(action)
        self.assertTrue(worker.ok, worker.error)

    def test_startup_pickup_height_return_and_shutdown(self):
        with self.arm_xy_edges():
            self.run_command(self.backend.start_queue_lifetime)
        row = self.rows[0]
        self.run_command(lambda: self.backend.load_queue_specimen(row.hole, row.sample_name, file_id=row.file_id))
        self.assertTrue(self.vacuum.is_valve_connected())
        self.assertEqual(self.dll234.outputs & 0x60, 0x60)
        self.assertAlmostEqual(self.context().sample_height, 2800, delta=5)
        self.run_command(self.backend.return_queue_specimen)
        self.assertEqual(self.dll234.outputs & 0x60, 0x20)
        self.run_command(self.backend.finish_queue_lifetime)
        self.assertEqual(self.dll234.outputs & 0x60, 0)
        self.assertIsNone(self.store.pending())

    def test_empty_cup_stops_before_the_valve_opens(self):
        with self.arm_xy_edges():
            self.run_command(self.backend.start_queue_lifetime)
        self.cup_floor = True
        row = self.rows[0]
        worker = self.command(lambda: self.backend.load_queue_specimen(row.hole, row.sample_name, file_id=row.file_id))
        self.assertFalse(worker.ok)
        self.assertIn('No specimen was found in cup 1', worker.error)
        self.assertFalse(self.dll234.outputs & 0x40)


class TrayNRMTest(unittest.TestCase):
    def test_halt_during_last_read_then_rerun_remaining_rows(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        root = self.enterContext(tempfile.TemporaryDirectory())
        config = self.enterContext(offline_profile(Path(root)))
        config.vacuum.auto_pump = True
        config.vacuum.mcc_outputs = {'pump': [0, 1, 5], 'valve': [0, 1, 6]}
        approve_outputs(config.vacuum)
        config.save()
        data = Path(config.general.data_dir) / 'detailed_records' / 'manual'
        window = MainWindow()
        queue = window._sample_queue
        self.assertFalse(queue.vacuum_note.isHidden())
        self.assertEqual(queue.vacuum_note.text(), 'Vacuum has no grip sensor - watch the first pickups')
        backend = window.measurement_backend()
        self.assertTrue(backend.simulated and window._vacuum_backend.simulated)
        names = [f'Tray-{slot:02}' for slot in range(1, 9)]
        for slot, name in enumerate(names, 1):
            queue.add_sample(position=str(slot), name=name, treatment='NRM')
        finished = []
        window._measurement.sample_run_finished.connect(lambda aborted, name: finished.append((name, aborted)))
        reading, resume = threading.Event(), threading.Event()
        read = backend.read_squid
        calls = []

        def hold_fourth_read():
            calls.append(True)
            if len(calls) == 4:
                reading.set()
                if not resume.wait(15):
                    raise TimeoutError('Halt never arrived')
            return read()

        def wait_for(condition):
            deadline = time.monotonic() + 30
            while not condition():
                app.processEvents()
                if time.monotonic() > deadline:
                    self.fail(window._sb_status.text())
                QtCore.QThread.msleep(5)

        def idle():
            return not window._has_active_automation()

        try:
            with patch.object(backend, 'read_squid', hold_fourth_read):
                queue._run_btn.click()
                wait_for(reading.is_set)
                queue._halt_btn.click()
                resume.set()
                wait_for(idle)
            self.assertEqual(finished, [(name, False) for name in names[:3]] + [(names[3], True)])
            stopped = data / names[3] / 'SIMULATED'
            self.assertFalse((stopped / 'detailed_measurements.txt').exists())
            self.assertTrue(json.loads((stopped / 'detailed_workflow_summary.json').read_bytes())['aborted'])
            self.assertEqual(queue.rerun_failed_samples(), 1)
            queue._run_btn.click()
            wait_for(idle)
            self.assertEqual(finished[4:], [(name, False) for name in names[3:]])
            self.assertEqual([row['status'] for row in queue.row_snapshot()], ['Done'] * 8)
            self.assertFalse(queue.vacuum_note.isHidden())
            for name in names:
                with self.subTest(name=name):
                    self.verify_bundle(data / name / 'SIMULATED', name)
        finally:
            resume.set()
            if not idle():
                window.halt_measurement()
                wait_for(idle)
            window._confirm_shutdown(prompt=False)
            window.deleteLater()
            app.processEvents()

    def verify_bundle(self, folder, name):
        provenance, summary, index = [
            json.loads((folder / f'detailed_{filename}').read_bytes())
            for filename in ('provenance.json', 'workflow_summary.json', 'artifact_index.json')]
        self.assertEqual(provenance['specimen'], name)
        self.assertEqual(provenance['labels'], ['NRM'])
        self.assertEqual(summary['completed_labels'], ['NRM'])
        self.assertEqual(summary['errors'], [])
        self.assertTrue(provenance['simulated'])
        for record in (summary, index):
            self.assertEqual(record['sample'], name)
            self.assertEqual(record['run_id'], provenance['run_id'])
            self.assertTrue(record['simulated'])
            self.assertFalse(record['aborted'])
        self.assertFalse(index.get('diagnostics_pending'))
        self.assertTrue((folder / 'SIMULATION.txt').is_file())
        self.assertEqual(len((folder / 'detailed_measurements.txt').read_bytes().splitlines()[2:]), 1)
        verified = set()
        for entry in index['artifacts']:
            if entry['required'] or entry['exists']:
                self.assertTrue(entry['exists'])
                content = (folder / entry['relative_path']).read_bytes()
                self.assertTrue(content)
                self.assertEqual(hashlib.sha256(content).hexdigest(), entry['sha256'])
                verified.add(entry['relative_path'])
        self.assertLessEqual({f'detailed_{file}' for file in (
            name, f'{name}.rmg', 'measurements.txt', 'specimens.txt',
            'provenance.json', 'workflow_summary.json', 'communication.tsv')}, verified)
