"""Read configured DAQ channels under an idle-station interlock."""

from contextlib import contextmanager
from dataclasses import dataclass
import re

from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore, default_safety_path

from .legacy_ini import _read_legacy_ini, _value


@dataclass(frozen=True)
class DaqChannel:
    protocol: int
    board: int
    kind: str
    channel: int
    range_or_port: int


def read_daq_channels(ini):
    parser = _read_legacy_ini(ini)
    channels = {}
    for key, value in parser.items("Boards"):
        match = re.fullmatch(r"(AI|DI|DO)-(\d+)-CH\d+", key)
        if not match:
            continue
        kind, index = match.groups()
        protocol = int(_value(parser, "Boards", "CommProtocol" + index))
        if protocol not in {1, 2}:
            continue
        board = int(_value(parser, "Boards", "BoardNum" + index))
        channel = int(value.split(",")[1])
        setting = 0
        if protocol == 1:
            property_name = "RangeType" if kind == "AI" else "DOutPortType"
            raw = _value(parser, "Boards", property_name + index)
            if raw is None:
                continue
            setting = int(raw)
        if min(board, channel, setting) >= 0:
            channels[key] = DaqChannel(protocol, board, kind, channel, setting)
    return channels


class DaqDiagnostics:
    def __init__(self, channels, *, mcc_factory, adwin, owns_station, store=None):
        self.channels = dict(channels)
        self.mcc_factory = mcc_factory
        self.mcc_boards = {}
        self.adwin = adwin
        self.relay_readback = None
        self.owns_station = owns_station
        self.store = store if store is not None else HardwareSafetyStore(default_safety_path())

    @contextmanager
    def _operation(self):
        with self.store.operation_lease():
            if self.owns_station() is not True or self.store.pending() is not None:
                raise HardwareSafetyError("DAQ diagnostics require the original station idle and exclusively owned.")
            yield

    def _mcc(self, board):
        if board not in self.mcc_boards:
            self.mcc_boards[board] = self.mcc_factory(board)
        return self.mcc_boards[board]

    def read(self, name):
        channel = self.channels[name]
        self.relay_readback = None
        with self._operation():
            if channel.protocol == 1:
                daq = self._mcc(channel.board)
                return (daq.analog_input(channel.channel, channel.range_or_port) if channel.kind == "AI"
                        else daq.digital_input(channel.range_or_port, channel.channel))
            if self.adwin is None or self.adwin.board.board_num != channel.board:
                raise HardwareSafetyError("Connect the original ADwin board before reading its channels.")
            if channel.kind == "AI":
                return self.adwin.get_adc(channel.channel)
            if channel.kind == "DI":
                if not 1 <= channel.channel <= 6:
                    raise ValueError("VB6 ADwin digital input requires a one-based bit in 1..6.")
                return (self.adwin.get_digin() >> (channel.channel - 1)) & 1
            # Preserve the channel meter's physical level and expose its logical
            # meaning from the same read, without taking a second sample.
            wiring = self.adwin.board.checked_output_wiring()
            self.relay_readback = wiring.evidence(self.adwin.get_digout())
            return (self.relay_readback["physical_word"] >> channel.channel) & 1

    def capture(self, name, samples, rate_hz, *, cancelled, timeout_s):
        ch = self.channels[name]
        if ch.protocol != 1 or ch.kind != "AI":
            raise ValueError("Background acquisition requires a configured MCC analog input.")
        with self._operation():
            return self._mcc(ch.board).scan_analog_input(
                ch.channel, ch.range_or_port, samples, rate_hz, cancelled=cancelled, timeout_s=timeout_s)

    def recover_capture(self, name):
        channel = self.channels[name]
        with self._operation():
            self.mcc_boards[channel.board].release_analog_scan()
