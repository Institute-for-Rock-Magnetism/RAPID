import unittest
from unittest.mock import Mock, patch

from rapid_main.diagnostic_services import DiagnosticContractError, SquidBackendAdapter
from updown_control.app import RawSquidClient, SquidCommunicationError
from vrm_logger.squid_serial import SquidSerialClient


class SerialTrace:
    is_open = True

    def __init__(self, events, replies):
        self.events = events
        self.replies = iter(replies)

    def write(self, payload):
        self.events.append(payload)
        return len(payload)

    def read(self, count):
        return bytes((next(self.replies),))

    def reset_input_buffer(self):
        pass

    def reset_output_buffer(self):
        pass

    def flush(self):
        pass


class LegacySquidActionsTest(unittest.TestCase):
    def test_initialize_and_isolated_read_wire_order(self):
        events = []
        client = RawSquidClient()
        client._serial = SerialTrace(events, b"12\r-0.5\rR1\r")
        with patch("updown_control.app.time.sleep", side_effect=events.append):
            client.initialize_legacy()
            self.assertEqual(client.read_legacy_diagnostic("X", "count"), 12)
            self.assertEqual(client.read_legacy_diagnostic("Y", "dvm"), -0.5)
            self.assertEqual(client.read_legacy_diagnostic("Z", "range"), "R1")
            with self.assertRaises(SquidCommunicationError):
                client.read_legacy_diagnostic("A", "range")
        self.assertEqual(events, [
            b"\rACR1\r", 0.05, b"\rACLC\r", 0.05, b"\rACSE\r", 0.05, b"\rACF1\r", 0.05, b"\rACLP\r",
            b"\rXLC\r", 0.12, b"\rXSC\r", b"\rYLD\r", 0.12, b"\rYSD\r", b"\rZSSR\r",
        ])

    def test_adapter_rejects_actions_without_ownership_or_with_station_latch(self):
        backend = SquidBackendAdapter()
        backend.connect_for_acquisition = Mock()
        with self.assertRaisesRegex(DiagnosticContractError, "ownership"):
            backend.run_legacy_diagnostic("initialize", owns_device=lambda: False)
        with (patch("rapidpy_common.hardware_safety.HardwareSafetyStore.pending", return_value={"family": "queue"}),
              patch("rapidpy_common.hardware_safety.ValveSafetyStore.pending", return_value=None)):
            with self.assertRaisesRegex(DiagnosticContractError, "original station"):
                backend.run_legacy_diagnostic("initialize", owns_device=lambda: True)
        backend.connect_for_acquisition.assert_not_called()

    def test_vrm_settles_before_each_observation_and_allows_zero_delay(self):
        events = []
        client = SquidSerialClient()
        client._serial = SerialTrace(events, b"1\r2\r" * 9)
        with patch("vrm_logger.squid_serial.time.sleep", side_effect=events.append):
            self.assertEqual(client.read_xyz_volts(), (-3, -3, -3))
            self.assertEqual(client.read_xyz_volts(), (-3, -3, -3))
            client.read_delay_s = 0
            self.assertEqual(client.read_xyz_volts(), (-3, -3, -3))
        frames = [b"\rALC\r", 0.1, b"\rALD\r", 0.12, b"\rXSC\r", b"\rXSD\r",
                  b"\rYSC\r", b"\rYSD\r", b"\rZSC\r", b"\rZSD\r"]
        self.assertEqual(events, [1.0, *frames, 1.0, *frames, *frames])
