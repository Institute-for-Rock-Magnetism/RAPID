from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import asdict
import os
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest

from adwin_comms import app as comms
from adwin_comms.relay_wizard import RelayWiringSetup
from af_clip_test import app as clip
from af_tuner import app as tuner
from rapid_main.autocal.station import NativeStation
from rapid_main.config import AfDemagConfig
from rapid_main.diagnostic_services import AfDemagBackendAdapter
from rapid_main.pulse_circuit import PulseCircuit, PulseCircuitError
from rapid_main.pulse_irm import plan_pulse_irm
from rapidpy_common.adwin_af import AdwinAFController, AdwinBoardConfig, AdwinCoilLimits, AdwinError
from rapidpy_common.af_diagnostic_safety import (
    ManualAdwinDiagnostic, recover_af_diagnostic, recover_af_diagnostic_by_boot, station_profile,
)
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore, default_safety_path
from rapidpy_common.relay_wiring import (
    CONFIRM_WIRING_MESSAGE, RelayWiring, load_relay_wiring, relay_wiring_path, save_relay_wiring,
)
from tests.acquisition_fakes import FakeClock
from tests.af_fakes import confirmed_relay_wiring
from tests.test_pulse_circuit import circuit_config


class FakeAdwin:
    def __init__(self, board):
        self.word = 0
        self.process_status = {}
        self.threads = []
        self.dll = Mock()
        self.dll.ADGetErrorCode.side_effect = lambda: self.record(0)
        self.dll.Set_Digout.side_effect = self.write
        self.dll.Get_Digout.side_effect = lambda device: self.record(self.word)
        self.dll.Set_DAC.side_effect = lambda *args: self.record(0)
        self.dll.Get_ADBPar.side_effect = lambda index, device: self.record(self.process_status.get(index, 0))
        self.dll.ADB_Start.side_effect = lambda *args: self.record(0)
        with patch("rapidpy_common.adwin_af._AdwinDll", return_value=self.dll):
            self.controller = AdwinAFController(board)

    def record(self, value):
        self.threads.append(threading.get_ident())
        return value

    def write(self, value, device):
        self.word = value
        return self.record(0)


class RelayWiringTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, RAPID_STATION_DATA_DIR=folder,
                                     RAPID_SAFETY_STATE=str(Path(folder) / "safety.json")))
        self.folder = Path(folder)
        self.wiring = RelayWiring(("af_common", "axial", "transverse", "irm", "axial", "unused"))
        self.enterContext(patch("rapidpy_common.adwin_af.time", SimpleNamespace(sleep=lambda _: None)))

    def test_masks_validation_and_migration(self):
        self.assertEqual((self.wiring.axial_mask, self.wiring.transverse_mask, self.wiring.irm_mask), (19, 5, 8))
        self.assertEqual(self.wiring.coil_specific("axial"), 18)
        for roles in (("axial",) * 7, ("axial",) * 6, ("axial", "transverse", "invalid", "unused", "unused", "unused")):
            with self.subTest(roles=roles), self.assertRaises(ValueError):
                RelayWiring(roles)
        migrated = load_relay_wiring({"AFAxialRelayMask": 3, "AFTransRelayMask": 5})
        self.assertEqual(migrated.roles, ("af_common", "axial", "transverse", "unused", "unused", "unused"))
        self.assertFalse(migrated.confirmed)
        self.assertFalse(relay_wiring_path().exists())
        self.assertFalse(load_relay_wiring({"AFAxialRelay": "DO-1-CH4"}).confirmed)

    def test_persistence_and_failed_replace_preserve_previous_wiring(self):
        path = self.folder / "station" / "relay_wiring.json"
        self.assertEqual(relay_wiring_path(), path)
        save_relay_wiring(self.wiring)
        with patch("rapidpy_common.relay_wiring.os.replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                save_relay_wiring(self.wiring.confirmed_in_tester("operator"))
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(load_relay_wiring({"AFAxialRelayMask": 3}), self.wiring)
        path.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "roles"):
            load_relay_wiring()

    def test_station_board_config_and_profile_contain_roles_and_version(self):
        confirmed = self.wiring.confirmed_in_tester("operator")
        save_relay_wiring(confirmed)
        board = AdwinBoardConfig.for_station(legacy={"AFAxialRelayMask": 3})
        self.assertEqual((board.axial_relay_mask, board.trans_relay_mask), (19, 5))
        self.assertEqual(AdwinBoardConfig(**asdict(board)), board)
        profile = station_profile(FakeAdwin(board).controller)
        self.assertEqual(profile["adwin_board"]["wiring"], confirmed.to_dict())
        save_relay_wiring(self.wiring)
        with self.assertRaisesRegex(AdwinError, CONFIRM_WIRING_MESSAGE):
            board.require_confirmed_wiring()

    def test_interlock_rejects_before_write_and_allows_unused_bits(self):
        wiring = RelayWiring(("af_common", "axial", "transverse", "irm", "unused", "unused")).confirmed_in_tester()
        fake = FakeAdwin(AdwinBoardConfig(wiring=wiring))
        fake.controller.recover_safe_field()
        fake.dll.Set_Digout.reset_mock()
        for word, reason in ((6, "both be connected"), (20, "unused outputs"),
                             (9, "IRM and AF"), (10, "IRM and AF"), (12, "IRM and AF"),
                             (17, "unused outputs"), (18, "unused outputs"), (36, "unused outputs"),
                             (40, "unused outputs"),
                             (64, "0..63"), (-1, "0..63")):
            with self.subTest(word=word), self.assertRaisesRegex(AdwinError, reason):
                fake.controller.set_digout(word)
        fake.dll.Set_Digout.assert_not_called()
        fake.controller.set_digout(32)
        fake.dll.Set_Digout.assert_called_once_with(32, 1)
        fake.controller.set_digout(48)
        self.assertEqual(fake.word, 48)

    def test_unconfirmed_and_unknown_allow_only_single_bits_outside_confirmation(self):
        wiring = RelayWiring(("af_common", "axial", "transverse", "unknown", "unused", "unused"), source="offline")
        with self.assertRaisesRegex(ValueError, "bits 3"):
            wiring.confirmed_in_tester()
        for proposal in (None, self.wiring, wiring):
            fake = FakeAdwin(AdwinBoardConfig(wiring=proposal))
            ctrl = fake.controller
            ctrl.recover_safe_field()
            fake.dll.Set_Digout.reset_mock()
            for word in range(1, 64):
                if word.bit_count() == 1:
                    ctrl.set_digout(word)
                else:
                    with self.assertRaisesRegex(AdwinError, CONFIRM_WIRING_MESSAGE):
                        ctrl.set_digout(word)
            self.assertEqual(fake.dll.Set_Digout.call_args_list, [call(1 << bit, 1) for bit in range(6)])
        fake.controller.confirm_relay_wiring_selection(self.wiring, "axial")
        self.assertEqual(fake.word, self.wiring.axial_mask)
        with self.assertRaisesRegex(AdwinError, CONFIRM_WIRING_MESSAGE):
            fake.controller.set_digout(self.wiring.axial_mask)

    def test_unconfirmed_controller_allows_drive_only_with_relays_off(self):
        fake = FakeAdwin(AdwinBoardConfig(wiring=self.wiring))
        ctrl = fake.controller
        ctrl.recover_safe_field()
        fake.dll.reset_mock()
        ctrl.set_dac(1, .1)
        output_calls = [entry for entry in fake.dll.mock_calls if entry[0] in {"Get_Digout", "Set_DAC"}]
        self.assertEqual(output_calls, [call.Get_Digout(1), call.Set_DAC(1, ctrl.voltage_to_count(.1), 1)])
        with self.assertRaisesRegex(AdwinError, "zero both DACs"):
            ctrl.set_digout(1)
        self.assertEqual(fake.word, 0)
        ctrl.set_dac(1, 0)
        fake.dll.Set_DAC.reset_mock()
        fake.word = 1
        with self.assertRaisesRegex(AdwinError, CONFIRM_WIRING_MESSAGE):
            ctrl.set_dac(1, .1)
        fake.dll.Set_DAC.assert_not_called()
        with self.assertRaisesRegex(AdwinError, CONFIRM_WIRING_MESSAGE):
            ctrl._start_output_process(1, 1)
        with self.assertRaisesRegex(AdwinError, "readback changed"):
            ctrl._start_output_process(1, 0)
        fake.dll.ADB_Start.assert_not_called()
        ctrl.set_digout(0)
        ctrl._start_output_process(1, 0)
        fake.dll.ADB_Start.assert_called_once()

    def test_nonzero_relay_readback_blocks_dac_after_wiring_changes_or_becomes_invalid(self):
        save_relay_wiring(self.wiring.confirmed_in_tester())
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        save_relay_wiring(RelayWiring().confirmed_in_tester())
        fake.word = 1
        with self.assertRaisesRegex(AdwinError, "wiring changed"):
            fake.controller.set_dac(1, .1)
        relay_wiring_path().write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(AdwinError, "Invalid station relay wiring"):
            fake.controller.set_dac(1, .1)
        fake.dll.Set_DAC.assert_not_called()
        fake.word = 0
        fake.controller.set_dac(1, .1)
        fake.dll.Set_DAC.assert_called_once()

    def test_hot_switch_checks_both_dacs_and_output_process_and_allows_off(self):
        fake = FakeAdwin(AdwinBoardConfig(wiring=self.wiring.confirmed_in_tester()))
        ctrl = fake.controller
        ctrl.set_digout(0)
        with self.assertRaisesRegex(AdwinError, "DAC state is unknown"):
            ctrl.set_digout(19)
        ctrl.set_dac(1, 0)
        with self.assertRaisesRegex(AdwinError, "DAC state is unknown"):
            ctrl.set_digout(19)
        ctrl.set_dac(2, 0)
        fake.process_status[-90] = 1
        with self.assertRaisesRegex(AdwinError, "process 10"):
            ctrl.set_digout(19)
        fake.process_status.clear()
        fake.dll.Get_ADBPar.reset_mock()
        ctrl.set_digout(19)
        self.assertEqual(fake.dll.Get_ADBPar.call_args_list, [call(index, 1) for index in range(-99, -89)])
        for channel in (1, 2):
            ctrl.set_dac(channel, .001)
            with self.assertRaisesRegex(AdwinError, "zero both DACs"):
                ctrl.set_digout(19)
            with self.assertRaisesRegex(AdwinError, "zero both DACs"):
                ctrl.set_af_relays("transverse")
            ctrl.set_digout(0)
            ctrl.set_dac(channel, 0)
        ctrl.set_digout(19)
        ctrl._start_output_process(1, 19)
        with self.assertRaisesRegex(AdwinError, "stop the ADwin process"):
            ctrl.set_digout(5)
        ctrl.set_digout(0)
        self.assertEqual(fake.word, 0)
        self.assertNotIn(call(5, 1), fake.dll.Set_Digout.call_args_list)

    def test_switch_over_verifies_zero_before_writing_new_word(self):
        fake = FakeAdwin(AdwinBoardConfig(wiring=self.wiring.confirmed_in_tester()))
        fake.controller.recover_safe_field()
        fake.dll.Set_Digout.reset_mock()
        fake.word = 19
        fake.controller.set_af_relays("transverse")
        self.assertEqual(fake.dll.Set_Digout.call_args_list, [call(0, 1), call(5, 1)])
        fake.dll.Set_Digout.reset_mock()
        fake.dll.Get_Digout.side_effect = [5, 5]
        with self.assertRaisesRegex(AdwinError, "relay-off readback"):
            fake.controller.set_af_relays("axial")
        fake.dll.Set_Digout.assert_called_once_with(0, 1)

    def test_boot_invalidates_previous_dac_zero_acknowledgements(self):
        board = AdwinBoardConfig(wiring=self.wiring.confirmed_in_tester())
        fake = FakeAdwin(board)
        ctrl = fake.controller
        ctrl.recover_safe_field()
        for booting in (ctrl, FakeAdwin(board).controller):
            booting._boot_board = Mock()
            booting.boot_board()
            with self.assertRaisesRegex(AdwinError, "DAC state is unknown"):
                ctrl.set_digout(1)
            ctrl.set_digout(0)
            ctrl.recover_safe_field()

    def test_settle_releases_dll_and_allows_immediate_off(self):
        wiring = self.wiring.confirmed_in_tester()
        selecting, other_board = [FakeAdwin(AdwinBoardConfig(board_num=n, wiring=wiring)) for n in (1, 2)]
        for fake in (selecting, other_board):
            fake.controller.recover_safe_field()
        settling, resume, off_done = (threading.Event() for _ in range(3))
        errors = []

        def sleep(_):
            settling.set()
            resume.wait(3)

        def select():
            try:
                selecting.controller.set_af_relays("axial")
            except AdwinError as exc:
                errors.append(str(exc))

        def off():
            other_board.controller.set_digout(1)
            selecting.controller.set_digout(0)
            off_done.set()

        with patch("rapidpy_common.adwin_af.time.sleep", sleep):
            workers = [threading.Thread(target=target) for target in (select, off)]
            workers[0].start()
            try:
                self.assertTrue(settling.wait(1))
                workers[1].start()
                self.assertTrue(off_done.wait(1))
            finally:
                resume.set()
                for worker in workers:
                    if worker.ident is not None:
                        worker.join(3)
        self.assertRegex(errors[0], "cancelled")
        self.assertNotIn(call(19, 1), selecting.dll.Set_Digout.call_args_list)

    def test_pending_recovery_names_changed_or_invalid_relay_file(self):
        saved = self.wiring.confirmed_in_tester()
        save_relay_wiring(saved)
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        store = HardwareSafetyStore(default_safety_path())
        token = store.begin("af_diagnostic", {}, station_profile(fake.controller))
        save_relay_wiring(RelayWiring().confirmed_in_tester())
        with self.assertRaisesRegex(HardwareSafetyError, r"relay_wiring.json.*Saved roles:.*bit 3=irm.*Current roles:.*bit 3=unused"):
            recover_af_diagnostic(fake.controller, store=store)
        relay_wiring_path().write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(HardwareSafetyError, r"relay_wiring.json.*Current roles: unavailable.*Recover with reboot in the ADwin tester"):
            recover_af_diagnostic(fake.controller, store=store)
        self.assertEqual(store.pending()["token"], token)
        fake.dll.Set_Digout.assert_not_called()
        fake.controller.boot_board = Mock()
        fake.controller.test_version = Mock(return_value=0)
        fake.dll.Get_Digout.side_effect = lambda device: 1
        with self.assertRaisesRegex(HardwareSafetyError, "reboot recovery failed"):
            recover_af_diagnostic_by_boot(fake.controller, store=store)
        self.assertEqual(store.pending()["token"], token)
        fake.dll.Get_Digout.side_effect = lambda device: fake.word
        recover_af_diagnostic_by_boot(fake.controller, store=store)
        self.assertIsNone(store.pending())

    def test_main_af_recovery_names_original_file_and_main_without_reboot(self):
        saved = self.wiring.confirmed_in_tester()
        save_relay_wiring(saved)
        profile = {"relay_wiring": saved.to_dict()}
        store = HardwareSafetyStore(default_safety_path())
        token = store.begin("af", {}, profile)
        save_relay_wiring(RelayWiring().confirmed_in_tester())
        with self.assertRaisesRegex(HardwareSafetyError, r"relay_wiring.json.*Saved roles:.*bit 3=irm.*Current roles:.*bit 3=unused.*RAPID main") as caught:
            store.pending(profile)
        self.assertNotIn("reboot", str(caught.exception))
        save_relay_wiring(saved)
        self.assertEqual(store.pending(profile)["token"], token)

    def test_active_manual_close_keeps_pending_record_if_the_file_changed(self):
        save_relay_wiring(self.wiring.confirmed_in_tester())
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        manual = ManualAdwinDiagnostic(fake.controller)
        manual.write({"word": 1}, lambda: fake.controller.set_digout(1))
        token = manual.store.pending()["token"]
        relay_wiring_path().write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(HardwareSafetyError, "relay_wiring.json.*Current roles: unavailable"):
            manual.close()
        self.assertEqual(fake.word, 0)
        self.assertEqual(manual.store.pending()["token"], token)

    def test_tuner_clip_and_main_fail_closed_before_output(self):
        tuner_worker = tuner.AutoTuneWorker(tuner.BackendConfig(), AdwinCoilLimits(), 5, 6, 1, 100, 1000, .2, .2, "axial")
        with self.assertRaisesRegex(AdwinError, CONFIRM_WIRING_MESSAGE):
            tuner_worker.prepare()
        worker = clip.AutoClipWorker(clip.BackendConfig(), AdwinCoilLimits(), "axial", clip.ClipTestConfig())
        failures = []
        worker.failed.connect(failures.append)
        with patch.object(clip, "AdwinAFController") as hardware:
            worker.run()
        hardware.assert_not_called()
        self.assertIn(CONFIRM_WIRING_MESSAGE, failures[0])

        fake = FakeAdwin(AdwinBoardConfig.for_station())
        fake.controller.test_version = Mock(return_value=1)
        adapter = AfDemagBackendAdapter(AfDemagConfig(), controller=fake.controller)
        with self.assertRaisesRegex(RuntimeError, CONFIRM_WIRING_MESSAGE):
            adapter.admit_ramp_guard("axial", 800)
        with self.assertRaisesRegex(RuntimeError, CONFIRM_WIRING_MESSAGE):
            adapter._run_protected_ramp(Mock())
        scan = Mock(af=adapter)
        with self.assertRaisesRegex(RuntimeError, CONFIRM_WIRING_MESSAGE):
            NativeStation(scan).run({"action": "autocal_af_curve"}, Mock(), before_finish=Mock())
        scan._transaction.assert_not_called()
        self.assertIn(CONFIRM_WIRING_MESSAGE, adapter.status())
        fake.dll.Set_Digout.assert_not_called()

    def test_adapter_reports_busy_unconfirmed_and_invalid_wiring(self):
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        fake.controller.test_version = Mock(return_value=1)
        adapter = AfDemagBackendAdapter(AfDemagConfig(), controller=fake.controller)
        store = HardwareSafetyStore(default_safety_path())
        save_relay_wiring(self.wiring)
        with self.assertRaisesRegex(RuntimeError, CONFIRM_WIRING_MESSAGE):
            adapter.require_relay_wiring()
        with store.operation_lease():
            save_relay_wiring(self.wiring.confirmed_in_tester())
            with self.assertRaisesRegex(RuntimeError, "changed while.*active"):
                adapter.require_relay_wiring()
        store.begin("af_diagnostic", {}, station_profile(fake.controller))
        with self.assertRaisesRegex(RuntimeError, "changed while.*pending"):
            adapter.require_relay_wiring()
        relay_wiring_path().write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "Invalid station relay wiring"):
            adapter.require_relay_wiring()

    def test_adapter_wiring_gate_also_works_when_init_is_bypassed(self):
        adapter = object.__new__(AfDemagBackendAdapter)
        adapter._controller = Mock()
        adapter._cfg = AfDemagConfig()
        with self.assertRaisesRegex(RuntimeError, CONFIRM_WIRING_MESSAGE):
            adapter.require_relay_wiring()
        with confirmed_relay_wiring():
            adapter.require_relay_wiring()
        self.assertFalse(relay_wiring_path().exists())

    def test_pulse_relay_write_passes_through_the_controller_interlock(self):
        confirmed = self.wiring.confirmed_in_tester()
        save_relay_wiring(confirmed)
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        fake.controller.boot_board = Mock()
        clock = FakeClock()
        daq = Mock(simulated=False)
        daq.analog_input.return_value = 0
        cfg = circuit_config()
        pulse = PulseCircuit(cfg, daq, fake.controller, sleep=clock.sleep,
                             monotonic=clock.monotonic, clock=clock.now)
        plan = plan_pulse_irm(50, "axial", cfg)
        for invalid_word in (6, 9, 64):
            with patch.object(pulse, "pulse_relay_word", return_value=invalid_word):
                with self.assertRaises(PulseCircuitError):
                    pulse.execute(plan, sample_id="s", run_id="r")
            self.assertNotIn(call(invalid_word, 1), fake.dll.Set_Digout.call_args_list)
            self.assertNotIn(call(cfg.digital_port, cfg.fire_bit, False), daq.digital_output.call_args_list)
        fake.controller.set_dac(2, .002)
        with self.assertRaisesRegex(PulseCircuitError, "zero both DACs"):
            pulse.execute(plan, sample_id="s", run_id="r")
        self.assertNotIn(call(8, 1), fake.dll.Set_Digout.call_args_list)

    def test_pulse_reloads_confirmed_roles_when_idle_and_refuses_during_operation(self):
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        old_board = fake.controller.board
        cfg = circuit_config()
        pulse = PulseCircuit(cfg, Mock(), fake.controller)
        plan = plan_pulse_irm(50, "axial", cfg)
        store = HardwareSafetyStore(default_safety_path())
        confirmed = self.wiring.confirmed_in_tester()
        with store.operation_lease():
            save_relay_wiring(confirmed)
            with self.assertRaisesRegex(AdwinError, "pending or active"):
                pulse.pulse_relay_word(plan)
        self.assertIs(fake.controller.board, old_board)
        self.assertEqual(pulse.pulse_relay_word(plan), 8)
        self.assertEqual(fake.controller.board.wiring, confirmed)
        replacement = RelayWiring(("af_common", "axial", "transverse", "unused", "unused", "irm"))
        save_relay_wiring(replacement.confirmed_in_tester())
        store.begin("pulse", {}, {"relay_wiring": confirmed.to_dict()})
        with self.assertRaisesRegex(AdwinError, "pending or active"):
            pulse.pulse_relay_word(plan)
        self.assertEqual(fake.controller.board.wiring, confirmed)

    def test_background_af_status_does_not_reload_and_owner_swaps_board(self):
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        old_board = fake.controller.board
        fake.controller.test_version = Mock(return_value=1)
        adapter = AfDemagBackendAdapter(AfDemagConfig(), controller=fake.controller)
        confirmed = self.wiring.confirmed_in_tester()
        save_relay_wiring(confirmed)
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.assertIn("wiring changed", pool.submit(adapter.status).result(timeout=3))
        self.assertIs(fake.controller.board, old_board)
        self.assertIn("Relay wiring confirmed", adapter.status())
        self.assertIsNot(fake.controller.board, old_board)
        self.assertFalse(old_board.wiring.confirmed)
        self.assertEqual(fake.controller.board.wiring, confirmed)
        self.assertEqual(fake.controller.board.axial_relay_mask, confirmed.axial_mask)

    def test_self_test_runs_dac_steps_and_refuses_coils_with_unconfirmed_wiring(self):
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        ctrl = fake.controller
        ctrl.test_version = Mock(return_value=1)
        ctrl.get_adc = Mock(side_effect=lambda _: ctrl.count_to_voltage(fake.dll.Set_DAC.call_args.args[1]))
        ctrl.set_par, ctrl.set_fpar, ctrl.get_fpar = Mock(), Mock(), Mock(return_value=0)
        worker = comms.SelfTestWorker(ctrl, 1, 1)
        results = []
        worker.step_done.connect(lambda message, passed: results.append((message, passed)))
        worker.run()
        loopback = [(message, ok) for message, ok in results if "DAC→ADC loopback" in message]
        self.assertEqual(len(loopback), 3)
        self.assertTrue(all(ok for _, ok in loopback), loopback)
        self.assertTrue(any(CONFIRM_WIRING_MESSAGE in message and not ok for message, ok in results))
        self.assertTrue(fake.dll.Set_Digout.called)
        self.assertTrue(all(args[0] == 0 for args, _ in fake.dll.Set_Digout.call_args_list))


class RelayWizardTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, RAPID_STATION_DATA_DIR=folder,
                                     RAPID_SAFETY_STATE=str(Path(folder) / "safety.json")))
        self.enterContext(patch("rapidpy_common.adwin_af.time", SimpleNamespace(sleep=lambda _: None)))
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.fake = FakeAdwin(AdwinBoardConfig.for_station())
        self.log = Mock()
        self.dialog = RelayWiringSetup(self.fake.controller, load_relay_wiring(), 1, log=self.log)
        self.dialog.show()
        self.addCleanup(self.close_dialog)

    def wait(self, condition):
        end = time.monotonic() + 3
        while not condition() and time.monotonic() < end:
            QTest.qWait(5)
        self.assertTrue(condition())

    def close_dialog(self):
        if self.dialog.isVisible():
            self.dialog.reject()
            self.wait(lambda: not self.dialog.isVisible())
        self.dialog.deleteLater()
        self.app.processEvents()

    def button(self, label):
        button = next((button for button in self.dialog.findChildren(QtWidgets.QPushButton)
                       if button.isVisible() and button.text() == label), None)
        self.assertIsNotNone(button, f"Missing {label}: {self.dialog._error.text()}")
        return button

    def click(self, label):
        QTest.mouseClick(self.button(label), QtCore.Qt.MouseButton.LeftButton)
        self.wait(lambda: self.dialog._worker is None)
        self.app.processEvents()

    def start(self, label):
        self.assertFalse(self.button(label).isEnabled())
        self.dialog.findChild(QtWidgets.QCheckBox).setChecked(True)
        self.click(label)

    def test_wizard_saves_after_irm_and_unused_checks_and_main_fires_with_new_masks(self):
        board = AdwinBoardConfig.for_station()
        main = FakeAdwin(board)
        main.controller.test_version = Mock(return_value=1)
        adapter = AfDemagBackendAdapter(AfDemagConfig(), controller=main.controller, thermal=Mock())
        with self.assertRaisesRegex(RuntimeError, CONFIRM_WIRING_MESSAGE):
            adapter.require_relay_wiring()
        self.start("Identify each output")
        roles = ("af_common", "axial", "transverse", "irm", "axial", "unused")
        for bit, role in enumerate(roles):
            self.click(f"Switch on bit {bit} alone")
            self.assertEqual(self.fake.word, 1 << bit)
            combo = next(widget for widget in self.dialog.findChildren(QtWidgets.QComboBox) if widget.isVisible())
            combo.setCurrentIndex(combo.findData(role))
            self.click("Switch off and continue")
            self.assertEqual(self.fake.word, 0)
        self.click("Verify axial and transverse at the relay box")
        self.dialog.findChild(QtWidgets.QLineEdit).setText("Operator")
        self.click("Select Axial AF")
        self.click("Yes")
        self.assertFalse(relay_wiring_path().exists())
        self.click("Select Transverse AF")
        self.assertEqual(self.fake.word, 5)
        self.click("Yes")
        self.click("Yes, all disconnected")
        self.assertFalse(relay_wiring_path().exists())
        self.click("Test IRM bit 3")
        self.assertEqual(self.fake.word, 8)
        self.assertFalse(relay_wiring_path().exists())
        self.click("Yes")
        self.assertEqual(self.fake.word, 0)
        self.click("Test unused bit 5")
        self.assertEqual(self.fake.word, 32)
        self.click("No")
        saved = load_relay_wiring()
        self.assertTrue(saved.confirmed)
        self.assertEqual(saved.roles, roles)
        self.assertEqual(saved.confirmed_by, "Operator")
        self.assertEqual(self.fake.word, 0)
        self.assertNotIn(threading.get_ident(), self.fake.threads)

        def fire(controller, method, request, **options):
            controller.recover_safe_field()
            word = controller.set_af_relays(request.active_coil)
            controller._start_output_process(1, word)
            return word

        with (patch("rapid_main.diagnostic_services.run_observed", side_effect=fire),
              patch.object(adapter, "validate_ramp_guard"), patch.object(adapter, "cooling", side_effect=nullcontext)):
            self.assertEqual(adapter._run_protected_ramp(SimpleNamespace(active_coil="axial", ramp_mode=3)), 19)
        self.assertIsNot(main.controller.board, board)
        self.assertIn(call(19, 1), main.dll.Set_Digout.call_args_list)
        main.dll.ADB_Start.assert_called_once()

    def test_setup_tests_and_verifies_proposed_polarity_before_replacing_file(self):
        for bit, role in [(1, "transverse"), (2, "axial")]:
            combo = self.dialog._table.cellWidget(bit, 1)
            combo.setCurrentIndex(combo.findData(role))
            self.dialog._table.cellWidget(bit, 2).setCurrentIndex(1)
        self.start("Confirm current wiring")
        self.assertEqual(self.fake.word, 6)
        for coil, expected in [("Axial", 3), ("Transverse", 5)]:
            self.click(f"Select {coil} AF")
            self.assertEqual(self.fake.word, expected)
            self.click("Yes")
        self.assertEqual(self.fake.word, 6)
        self.assertFalse(relay_wiring_path().exists())
        self.click("Yes, all disconnected")
        for bit in range(3, 6):
            self.assertEqual(self.fake.word, 6)
            self.click(f"Test unused bit {bit}")
            self.assertEqual(self.fake.word, 6 | (1 << bit))
            self.assertFalse(relay_wiring_path().exists())
            self.click("No")
        self.assertTrue(self.dialog.outputs_verified_off)
        self.assertEqual(self.fake.word, 6)
        self.assertNotIn(call(0, 1), self.fake.dll.Set_Digout.call_args_list)
        saved = load_relay_wiring()
        self.assertTrue(saved.confirmed)
        self.assertEqual(saved.active_low, (1, 2))
        self.assertEqual(saved.roles[1:3], ("transverse", "axial"))

    def test_coils_still_connected_when_off_are_not_saved(self):
        # Both coil selections look right with this wiring. Only "off" is wrong.
        self.start("Confirm current wiring")
        for coil in ("Axial", "Transverse"):
            self.click(f"Select {coil} AF")
            self.click("Yes")
        self.assertEqual(self.fake.word, 0)
        self.click("No, something is still connected")
        self.assertIn("connect when their signal is LOW", self.dialog._error.text())
        self.assertTrue(self.dialog.outputs_verified_off)
        self.assertFalse(relay_wiring_path().exists())
        for bit, role in [(1, "transverse"), (2, "axial")]:
            combo = self.dialog._table.cellWidget(bit, 1)
            combo.setCurrentIndex(combo.findData(role))
            self.dialog._table.cellWidget(bit, 2).setCurrentIndex(1)
        self.start("Confirm current wiring")
        self.assertEqual(self.fake.word, 6)

    def test_proposed_low_bits_reject_stuck_zero_and_keep_setup_pending(self):
        for bit in (1, 2):
            self.dialog._table.cellWidget(bit, 2).setCurrentIndex(1)
        self.start("Confirm current wiring")
        self.fake.dll.Get_Digout.side_effect = lambda dev: 0
        self.click("Cancel")
        self.assertFalse(self.dialog.outputs_verified_off)
        self.assertIsNotNone(self.dialog._manual.store.pending())
        self.button("Close anyway (outputs NOT verified)")
        self.assertFalse(relay_wiring_path().exists())
        self.fake.dll.Get_Digout.side_effect = lambda dev: self.fake.word
        self.click("Retry")
        self.assertEqual(self.fake.word, 6)
        self.assertTrue(self.dialog.outputs_verified_off)
        self.assertFalse(relay_wiring_path().exists())

    def test_not_sure_requires_retest(self):
        self.start("Identify each output")
        roles = (*RelayWiring().roles[:5], "unknown")
        for bit, role in enumerate(roles):
            self.click(f"Switch on bit {bit} alone")
            combo = next(widget for widget in self.dialog.findChildren(QtWidgets.QComboBox) if widget.isVisible())
            combo.setCurrentIndex(combo.findData(role))
            self.click("Switch off and continue")
        self.assertIn("bits 5", self.dialog._error.text())
        self.assertFalse(relay_wiring_path().exists())

    def test_quick_confirmation_requires_yes_for_every_irm_bit(self):
        proposed = RelayWiring(("af_common", "axial", "transverse", "irm", "irm", "unused"))
        for bit, role in enumerate(proposed.roles):
            combo = self.dialog._table.cellWidget(bit, 1)
            combo.setCurrentIndex(combo.findData(role))
        self.start("Confirm current wiring")
        self.click("Select Axial AF")
        self.click("Yes")
        self.click("Select Transverse AF")
        self.click("Yes")
        self.click("Yes, all disconnected")
        self.click("Test IRM bit 3")
        self.assertEqual(self.fake.word, 8)
        self.assertTrue(any("Did ONLY the IRM relay switch (no AF coil relay)?" in label.text()
                            for label in self.dialog.findChildren(QtWidgets.QLabel) if label.isVisible()))
        self.click("Yes")
        self.click("Test IRM bit 4")
        self.assertEqual(self.fake.word, 16)
        self.click("No")
        self.button("Switch on bit 0 alone")
        self.assertEqual(self.fake.word, 0)
        self.assertFalse(relay_wiring_path().exists())

    def test_unused_observation_can_reject(self):
        self.start("Confirm current wiring")
        self.click("Select Axial AF")
        self.click("Yes")
        self.click("Select Transverse AF")
        self.click("Yes")
        self.click("Yes, all disconnected")
        self.click("Test unused bit 3")
        self.assertEqual(self.fake.word, 8)
        self.click("Yes")
        self.button("Switch on bit 0 alone")
        self.assertEqual(self.fake.word, 0)
        self.assertFalse(relay_wiring_path().exists())

    def test_direct_done_with_bit_held_verifies_zero_before_dismissal(self):
        self.start("Identify each output")
        self.click("Switch on bit 0 alone")
        self.assertEqual(self.fake.word, 1)
        self.fake.dll.reset_mock()
        self.dialog.done(QtWidgets.QDialog.DialogCode.Accepted)
        self.wait(lambda: not self.dialog.isVisible())
        self.assertTrue(self.dialog.outputs_verified_off)
        self.assertEqual(self.fake.word, 0)
        self.fake.dll.Get_Digout.assert_called()
        self.fake.dll.ADboot.assert_not_called()

    def test_close_failure_offers_retry_and_logs_close_anyway(self):
        with patch.object(self.fake.controller, "recover_safe_field", side_effect=AdwinError("Board unreachable")):
            self.click("Cancel")
            self.click("Retry")
            self.click("Close anyway (outputs NOT verified)")
        self.assertFalse(self.dialog.isVisible())
        self.assertFalse(self.dialog.outputs_verified_off)
        self.log.assert_called_once_with("Relay Wiring Setup closed with outputs NOT verified: AF diagnostic recovery failed: Board unreachable")

    def test_quick_confirmation_no_returns_to_identification_and_cancel_clears(self):
        self.start("Confirm current wiring")
        self.click("Select Axial AF")
        self.click("No")
        self.assertEqual(self.fake.word, 0)
        self.click("Switch on bit 0 alone")
        self.assertEqual(self.fake.word, 1)
        self.click("Cancel")
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.fake.word, 0)
        self.assertFalse(relay_wiring_path().exists())
        self.assertNotIn(threading.get_ident(), self.fake.threads)


if __name__ == "__main__":
    unittest.main()
