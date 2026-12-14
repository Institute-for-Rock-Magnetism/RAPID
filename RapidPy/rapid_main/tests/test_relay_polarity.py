"""Relay polarity regression tests. Only injected ADwin calls and temporary station data."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from rapid_main.daq_diagnostics import DaqChannel, DaqDiagnostics
from rapidpy_common.adwin_af import AdwinBoardConfig, AdwinError
from rapidpy_common.af_diagnostic_safety import recover_af_diagnostic_by_boot, station_profile
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore, default_safety_path
from rapidpy_common.relay_wiring import RelayWiring, load_relay_wiring, relay_wiring_path, save_relay_wiring
from tests.test_relay_wiring import FakeAdwin


class RelayPolarityTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, RAPID_STATION_DATA_DIR=str(self.folder),
                                     RAPID_SAFETY_STATE=str(self.folder / "state.json")))
        self.enterContext(patch("rapidpy_common.adwin_af.time.sleep"))
        self.wiring = RelayWiring(("af_common", "transverse", "axial", "unused", "unused", "unused"),
                                  active_low=(1, 2)).confirmed_in_tester()
        self.fake = FakeAdwin(AdwinBoardConfig(wiring=self.wiring, bin_folder=str(self.folder)))
        self.ctrl = self.fake.controller

    def test_round_trip_and_full_station_words(self):
        w = self.wiring
        self.assertEqual(w.safe_off_word, 0b000110)
        self.assertEqual((w.axial_mask, w.transverse_mask), (5, 3))
        self.assertEqual((w.axial_word, w.transverse_word), (3, 5))
        mixed = RelayWiring(("af_common", "transverse", "axial", "irm", "axial", "unused"),
                            active_low=(0, 2, 3))
        self.assertEqual(mixed.irm_word, 5)
        for wiring in (w, mixed, RelayWiring()):
            for mask in range(64):
                self.assertEqual(wiring.logical_mask(wiring.physical_word(mask)), mask)
        for invalid in (64, -1, True, 0.5, "6"):
            with self.assertRaises(ValueError):
                w.logical_mask(invalid)

    def test_v1_retains_confirmation_and_profile_until_explicit_save(self):
        old = dict(RelayWiring().confirmed_in_tester("operator").to_dict(), version=1)
        del old["active_low"]
        relay_wiring_path().write_text(json.dumps(old), encoding="utf-8")
        w = load_relay_wiring()
        self.assertTrue(w.confirmed)
        self.assertEqual((w.active_low, w.safe_off_word, w.axial_word, w.transverse_word), ((), 0, 3, 5))
        self.assertEqual(AdwinBoardConfig.for_station().profile()["wiring"], old)
        save_relay_wiring(w)
        self.assertEqual(load_relay_wiring().version, 2)
        save_relay_wiring(self.wiring)
        self.assertEqual(load_relay_wiring(), self.wiring)

    def test_reject_unknown_unused_or_invalid_polarity(self):
        for invalid in ((-1,), (6,), (3,), (1, 1), (False,), ("1",), (1.0,), None):
            with self.subTest(bits=invalid), self.assertRaises(ValueError):
                RelayWiring(active_low=invalid)
        with self.assertRaises(ValueError):
            RelayWiring((*self.wiring.roles[:5], "unknown"), active_low=(5,))
        with self.assertRaises(ValueError):
            RelayWiring(version=1, active_low=(1,))

    def test_recovery_withholds_then_verifies_and_records_both_words(self):
        self.ctrl.recover_safe_field(clear_relays=False)
        self.fake.dll.Set_Digout.assert_not_called()
        self.assertEqual(self.ctrl.recover_safe_field(clear_relays=True), 6)
        self.fake.dll.Set_Digout.assert_called_once_with(6, 1)
        self.assertTrue(self.ctrl.last_safe_field_recovery["safe_state_confirmed"])
        self.fake.dll.Get_Digout.side_effect = lambda dev: 0
        with self.assertRaisesRegex(AdwinError, "not verified"):
            self.ctrl.recover_safe_field()
        record = self.ctrl.last_safe_field_recovery
        self.assertFalse(record["safe_state_confirmed"])
        self.assertEqual(record["observations"][-1], dict(action="relay_readback", value=0,
                                                         logical_mask=6, physical_word=0))

    def test_daq_channel_keeps_raw_level_and_decodes_same_sample(self):
        self.fake.word = 6
        diagnostic = DaqDiagnostics({"line": DaqChannel(2, 1, "DO", 2, 0)}, mcc_factory=Mock(),
                                    adwin=self.ctrl, owns_station=lambda: True)
        self.assertEqual(diagnostic.read("line"), 1)
        self.assertEqual(diagnostic.relay_readback, dict(physical_word=6, logical_mask=0))
        self.fake.dll.Get_Digout.assert_called_once_with(1)

    def test_physical_zero_never_bypasses_interlocks(self):
        self.ctrl.recover_safe_field()
        self.fake.dll.reset_mock()
        with self.assertRaisesRegex(AdwinError, "both be connected"):
            self.ctrl.set_digout(0)
        self.fake.word = 0
        with self.assertRaisesRegex(AdwinError, "both be connected"):
            self.ctrl.set_dac(1, .1)
        with self.assertRaisesRegex(AdwinError, "both be connected"):
            self.ctrl._start_output_process(1, 0)
        self.fake.dll.ADB_Start.assert_not_called()
        self.fake.dll.Set_DAC.assert_not_called()
        self.fake.dll.Set_Digout.assert_not_called()
        for coil, word in (("axial", 3), ("transverse", 5), ("off", 6)):
            self.assertEqual(self.ctrl.set_af_relays(coil), word)
        self.assertEqual(self.fake.dll.Set_Digout.call_args_list,
                         [call(value, 1) for value in (6, 3, 6, 5, 6)])

    def test_boot_and_process_load_verify_before_continuing(self):
        self.ctrl._boot_board = Mock()
        self.fake.dll.ADBload.return_value = 1
        self.ctrl.boot_for_relay_selection()
        self.ctrl.load_process()
        traffic = [c[0] for c in self.fake.dll.mock_calls if c[0] != "ADGetErrorCode"]
        self.assertEqual(traffic, ["Set_Digout", "Get_Digout", "Set_DAC", "Set_DAC",
                                   "ADBload", "Set_Digout", "Get_Digout"])
        self.assertEqual(self.fake.dll.Set_Digout.call_args_list, [call(6, 1), call(6, 1)])
        self.fake.dll.reset_mock()
        self.fake.dll.Get_Digout.side_effect = lambda dev: 0
        for operation in (self.ctrl.boot_for_relay_selection, self.ctrl.load_process):
            with self.assertRaisesRegex(AdwinError, "relay-off readback"):
                operation()
        self.fake.dll.Set_DAC.assert_not_called()
        self.fake.dll.ADB_Start.assert_not_called()

    def test_stale_active_high_controller_cannot_write_or_verify_zero(self):
        save_relay_wiring(RelayWiring().confirmed_in_tester())
        fake = FakeAdwin(AdwinBoardConfig.for_station())
        save_relay_wiring(self.wiring)
        with self.assertRaisesRegex(AdwinError, "polarity changed"):
            fake.controller.recover_safe_field()
        self.assertFalse(fake.controller.last_safe_field_recovery["safe_state_confirmed"])
        fake.dll.Set_Digout.assert_not_called()
        with self.assertRaisesRegex(AdwinError, "polarity changed"):
            fake.controller.set_dac(1, .1)
        fake.controller.reload_confirmed_wiring()
        self.assertEqual(fake.controller.recover_safe_field(), 6)

    def test_boot_recovery_mismatch_keeps_pending(self):
        self.ctrl._boot_board = Mock()
        self.ctrl.test_version = Mock(return_value=1)
        store = HardwareSafetyStore(default_safety_path())
        token = store.begin("af_diagnostic", {}, station_profile(self.ctrl))
        self.fake.dll.Get_Digout.side_effect = lambda dev: 0
        with self.assertRaises(HardwareSafetyError):
            recover_af_diagnostic_by_boot(self.ctrl, store=store)
        self.assertEqual(store.pending()["token"], token)
        self.ctrl.test_version.assert_not_called()
        self.fake.dll.Get_Digout.side_effect = lambda dev: self.fake.word
        recover_af_diagnostic_by_boot(self.ctrl, store=store)
        self.assertIsNone(store.pending())
        self.assertEqual(self.fake.word, 6)
