from pathlib import Path
import unittest
from types import SimpleNamespace

from rapid_main.af_thermal import AfThermalProtection
from rapid_main.config import AppConfig
from rapid_main.diagnostic_services import AfDemagBackendAdapter
from rapid_main.legacy_ini import import_vb6_ini
from rapidpy_common.adwin_af import AdwinRampRequest
from tests.af_fakes import configured_af, confirmed_relay_wiring


class InjectedDaq:
    board = 0

    def __init__(self, readings):
        self.readings = iter(readings)
        self.events = []
        self.high = False
        self.fail_off_readback = False

    def analog_input(self, channel, voltage_range):
        self.events.append(("read", channel, voltage_range))
        return (next(self.readings) + 260.62) / 53.588

    def digital_output(self, port, bit, high):
        self.events.append(("write", port, bit, high))
        self.high = high

    def digital_input(self, port, bit):
        self.events.append(("verify", port, bit))
        return int(self.high or self.fail_off_readback)


class AfThermalTest(unittest.TestCase):
    def setUp(self):
        self.config = configured_af(
            temperature_inputs=[[0, 2, 100], [0, 3, 100]], temperature_slope=53.588,
            temperature_offset=260.62, temperature_hot=40, cooler_enabled=True,
            cooler_output=[0, 1, 2],
        )

    def make_protection(self, readings):
        daq = InjectedDaq(readings)
        sleeps, notices = [], []
        protection = AfThermalProtection(self.config, daq_factory=lambda board: daq,
                                         sleep=sleeps.append, notify=notices.append)
        return protection, daq, sleeps, notices

    def test_temperature_gate_precedes_adwin_and_honors_hysteresis(self):
        self.enterContext(confirmed_relay_wiring())
        protection, daq, sleeps, notices = self.make_protection([40, 20, 34, 36, 34, 34])

        result = SimpleNamespace(adc_peak_v=1., ramp_peak_v=1.)

        class Controller:
            def test_version(self):
                return 1

            def run_ramp(self, request, *, guard):
                daq.events.append(("ramp", request))
                return result

        adapter = AfDemagBackendAdapter(self.config, controller=Controller(), thermal=protection)
        self.assertEqual(daq.events, [])
        request = AdwinRampRequest(1., 1., .5, 100., .5, "axial", ramp_mode=2)
        self.assertEqual(adapter._run_protected_ramp(request), result)
        self.assertEqual(daq.events, [
            ("write", 1, 2, True), ("verify", 1, 2),
            *[("read", 2, 100), ("read", 3, 100)] * 3,
            ("ramp", request),
            ("write", 1, 2, False), ("verify", 1, 2),
        ])
        self.assertEqual(sleeps, [0.1] * 20)
        self.assertEqual(len(notices), 2)

    def test_sensor_fault_and_cancel_each_leave_cooler_verified_off(self):
        for temperatures, cancelled, failure in (
            ([-260.62, 20], lambda: False, RuntimeError),
            ([50, 20], lambda: bool(sleeps), InterruptedError),
        ):
            with self.subTest(failure=failure):
                protection, daq, sleeps, _ = self.make_protection(temperatures)
                with self.assertRaises(failure), protection.cooling():
                    protection.wait_before_ramp(cancelled)
                self.assertEqual(daq.events[-2:], [("write", 1, 2, False), ("verify", 1, 2)])

    def test_failed_off_readback_latches_until_recovery(self):
        protection, daq, _, _ = self.make_protection([])
        with self.assertRaisesRegex(RuntimeError, "unverified"), protection.cooling():
            daq.fail_off_readback = True
        with self.assertRaisesRegex(RuntimeError, "recovery"), protection.cooling():
            self.fail("Unverified cooler permitted a second action.")
        daq.fail_off_readback = False
        protection.recover_cooler()
        with protection.cooling():
            pass
        self.assertFalse(daq.high)

    def test_station_ini_disables_sensors_and_selects_the_legacy_cooler_bit(self):
        config = AppConfig()
        self.assertFalse(config.af_demag.cooler_enabled)
        ini = Path(__file__).resolve().parents[3] / "VB6" / "settings" / "Paleomag_v3.INI"
        import_vb6_ini(config, ini)
        self.assertEqual(config.af_demag.temperature_inputs, [])
        self.assertEqual(config.af_demag.temperature_slope, 53.588)
        self.assertFalse(config.af_demag.cooler_enabled)
        self.assertEqual(config.af_demag.cooler_output, [0, 1, 2])
