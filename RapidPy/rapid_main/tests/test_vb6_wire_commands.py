"""VB6 wire-level regressions using injected serial and ADwin interfaces."""
import unittest
from unittest.mock import Mock, call, patch

from rapidpy_common.adwin_af import AdwinAFController, AdwinBoardConfig, AdwinRampRequest
from rapidpy_common.hardware import MotorAxisConfig, MotorSerialClient
from updown_control.app import VacuumController
from tests.af_fakes import confirmed_relay_wiring


class MotorWireTests(unittest.TestCase):
    def test_lift_retries_from_midpoint_to_original_position(self):
        def position_reply(position):
            words = f"{position & 0xffffffff:08X}"
            return f"#123456789{words[:4]} {words[4:]}\r".encode("ascii")

        ack = b"@16 ACK 0000\r"
        missed = position_reply(-799)
        at_target = position_reply(-1000)
        transport = Mock(is_open=True)
        transport.read_until.side_effect = [
            position_reply(0),
            ack, ack, ack, missed, missed,
            ack, ack, ack, position_reply(-400),
            ack, ack, ack, at_target, at_target,
        ]
        client = MotorSerialClient()
        client._serial = transport
        axis = MotorAxisConfig("Up/Down", 3, 16, "COM5")

        with patch.object(client, "wait_for_motor_stop"):
            result = client.updown_move(axis, -1000, 1)

        self.assertTrue(result.success)
        commands = [
            b"@16 12 1\r\n",
            b"@16 0\r\n", b"@16 1 65535\r\n", b"@16 134 -1000 96637 8500000 0 0\r\n",
            b"@16 12 1\r\n", b"@16 12 1\r\n",
            b"@16 0\r\n", b"@16 1 65535\r\n", b"@16 134 -400 96637 2500000 0 0\r\n",
            b"@16 12 1\r\n",
            b"@16 0\r\n", b"@16 1 65535\r\n", b"@16 134 -1000 96637 8500000 0 0\r\n",
            b"@16 12 1\r\n", b"@16 12 1\r\n",
        ]
        expected_io = []
        for command in commands:
            expected_io.extend([
                call.reset_input_buffer(), call.reset_output_buffer(), call.write(command),
                call.flush(), call.read_until(b"\r"),
            ])
        self.assertEqual(transport.mock_calls, expected_io)


class VacuumWireTests(unittest.TestCase):
    def test_connect_and_reset_use_vb6_serial_framing_and_pauses(self):
        controller = VacuumController()
        transport = Mock(is_open=True)
        transport.read.side_effect = [b"O", b"K", b"\r"]

        with (
            patch("updown_control.app.serial.Serial", return_value=transport) as factory,
            patch("updown_control.app.time.sleep") as sleep,
        ):
            controller.connect("COM3")
            transport.write.assert_not_called()
            controller.reset()

        factory.assert_called_once_with(
            port="COM3", baudrate=9600, bytesize=8, parity="N", stopbits=1,
            timeout=.30, write_timeout=.30,
        )
        self.assertTrue(transport.rts)
        self.assertEqual(transport.write.call_args_list, [
            call(b"\r"), call(b"10R00"), call(b"\r"),
            call(b"\r"), call(b"10TFF"), call(b"\r"),
        ])
        self.assertEqual(sleep.call_args_list, [call(.10)] * 3 + [call(.20)] + [call(.10)] * 3)
        self.assertEqual(controller.acknowledgements, ({"command": "10TFF", "reply": "OK"},))


class AdwinWireTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(confirmed_relay_wiring())

    def test_ramp_parameter_order_and_legacy_rounded_periods(self):
        with patch("rapidpy_common.adwin_af._AdwinDll") as dll_factory:
            controller = AdwinAFController(board=AdwinBoardConfig.for_station(
                board_num=6, ramp_dac_chan=2, monitor_adc_chan=3))
        commands = Mock()
        commands.start.return_value = 0
        commands.relays.return_value = controller.board.trans_relay_mask
        commands.read_par.side_effect = {4: 7, 5: 25, 6: 30, 7: 3, 8: 4}.__getitem__
        commands.read_fpar.return_value = 1.0
        dll_factory.return_value.ADB_Start = commands.start
        dll_factory.return_value.Set_DAC.return_value = 0
        dll_factory.return_value.ADGetErrorCode.return_value = 0
        controller.boot_board = commands.boot
        controller.set_af_relays = commands.relays
        controller.get_digout = Mock(return_value=controller.board.trans_relay_mask)
        controller.clear_all_processes = commands.clear
        controller.load_process = commands.load
        controller.set_par = commands.par
        controller.set_fpar = commands.fpar
        controller.get_par = commands.read_par
        controller.get_fpar = commands.read_fpar

        # VB6 CLng rounds these three parameters to nearest, ties to even.
        request = AdwinRampRequest(
            slope_up=1, slope_down=4, peak_monitor_voltage=1,
            sine_freq_hz=5, ramp_peak_voltage=2, active_coil="transverse",
            ramp_mode=2, hold_ms=350, io_rate_hz=15_000,
        )
        result = controller.run_ramp(request)

        self.assertEqual(commands.mock_calls[:20], [
            call.boot(), call.clear(), call.load(), call.relays("transverse", one_chan_on=True),
            call.fpar(31, 1), call.fpar(32, 4), call.fpar(33, 1),
            call.fpar(34, 5), call.fpar(35, 2), call.fpar(36, 10), call.fpar(37, 10),
            call.par(31, 2), call.par(32, 2), call.par(33, 3), call.par(34, 2667),
            call.par(35, 5), call.par(36, 2), call.par(37, 2), call.par(38, 1),
            call.start(1, 6),
        ])
        self.assertEqual((result.out_count, result.in_count), (15, 20))


class PositionReplyGuardTests(unittest.TestCase):
    """Guards added after the 2026-12-10 audit; stricter than VB6 on purpose."""

    def test_only_an_ack_is_read_as_a_position(self):
        from rapidpy_common.hardware import HardwareError, MotorSerialClient

        self.assertEqual(MotorSerialClient._parse_position("# 10 000C FFFF FCE1"), -799)
        for reply in ("! 10 000C 0004", "  10 000C 0004 0001", "000C 0004", ""):
            with self.assertRaises(HardwareError):
                MotorSerialClient._parse_position(reply)

    def test_lift_retry_never_leaves_the_commanded_travel(self):
        from types import SimpleNamespace
        from rapidpy_common.hardware import HardwareError, MotorSerialClient

        client = MotorSerialClient.__new__(MotorSerialClient)
        client.config = SimpleNamespace(lift_speed_slow=1, lift_speed_normal=2, lift_speed_fast=3)
        readings = iter((0, 786436))
        moves = []
        client.read_position = lambda axis: next(readings)
        client.move_motor = lambda axis, target, *a, **k: moves.append(target)
        with self.assertRaises(HardwareError):
            client.updown_move(SimpleNamespace(motor_id=16), -97500, 1)
        self.assertEqual(moves, [-97500])
