"""Independent calibrated ARM DC bias, including active-low gate cleanup."""
import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import uuid

from .twin.model import Channel, FieldKind, FieldPhase, ValueKind
from .twin.producers import field_event, scope
from .communication_log import CommunicationLogger
from rapidpy_common.mcc_daq import MccDaq


@dataclass(frozen=True)
class ArmBiasOffRecord:
    record_id: str
    configuration: dict
    gate_readback: int | None
    safe_state_confirmed: bool
    error: str
    timestamp_iso: str
    simulated: bool = False
    schema: str = 'rapidpy.arm.outputs_off.v1'

    def to_dict(self):
        return asdict(self)


def plan_arm_bias(bias_mT, cfg):
    bias = float(bias_mT)
    if not cfg.arm_enabled or not cfg.arm_calibration_source.strip():
        raise ValueError("Enabled and calibrated ARM bias circuitry is required.")
    if any(not math.isfinite(float(value)) or value <= 0 for value in
           (cfg.arm_bias_max_mT, cfg.arm_voltage_per_mT, cfg.arm_voltage_max)):
        raise ValueError("ARM bias field/voltage limits and conversion must be positive and finite.")
    if not math.isfinite(bias) or not 0 <= bias <= cfg.arm_bias_max_mT:
        raise ValueError("ARM bias is outside its calibrated field limits.")
    voltage = bias * cfg.arm_voltage_per_mT
    if not 0 <= voltage <= min(10, cfg.arm_voltage_max):
        raise ValueError("ARM bias exceeds its calibrated voltage limit.")
    if any(not isinstance(value, int) or value < 0 for value in
           (cfg.arm_board, cfg.arm_dac_channel, cfg.arm_gate_bit, cfg.arm_digital_port, cfg.arm_voltage_range)):
        raise ValueError("ARM MCC board, DAC channel and gate must be configured.")
    return voltage


def reset_after_bias(adapter, bias, *, recovery=False):
    """Stop AF even when a failed bias zero prevents switching the relay word."""
    if isinstance(bias, ArmBiasBackend) and bias.bias_zero_confirmed is not True:
        adapter._controller.recover_safe_field(clear_relays=False)
        raise RuntimeError("AF relay clear withheld because ARM DAC zero is unverified.")
    return adapter.recover_field() if recovery else adapter.reset_field()


class ArmBiasBackend:
    simulated = False

    def __init__(self, cfg, *, controller=None, twin_feed=None):
        self._twin_feed = twin_feed
        plan_arm_bias(0, cfg)
        self.cfg = cfg
        self.bias_zero_confirmed = False
        self.controller = controller if controller is not None else MccDaq(cfg.arm_board)
        if getattr(self.controller, "simulated", False) is True:
            raise ValueError("A simulated DAQ cannot supply live ARM bias.")
        self.logger = CommunicationLogger("MCC_ARM", port=f"board:{cfg.arm_board}")
        self.should_cancel = lambda: False
        self.sleep = time.sleep

    def is_connected(self):
        return self.controller is not None

    def status(self):
        return "Independent MCC ARM bias circuit connected"

    def communication_events(self):
        return tuple(self.logger.transcript.events)

    def _write(self, action, operation):
        self.logger.sent(action, detail="ARM bias circuit output")
        try:
            result = operation()
        except Exception as exc:
            self.logger.error(str(exc), payload=action)
            raise
        self.logger.received(str(result), detail="MCC output acknowledged; physical field readback pending")

    def _voltage(self, voltage):
        self.bias_zero_confirmed = False
        self._write(f"DAC channel={self.cfg.arm_dac_channel} voltage={voltage:g}",
                    lambda: self.controller.analog_output(self.cfg.arm_dac_channel, voltage, self.cfg.arm_voltage_range))

    def _gate(self, high):
        self._write(f"gate bit={self.cfg.arm_gate_bit} high={int(high)}",
                    lambda: self.controller.digital_output(self.cfg.arm_digital_port, self.cfg.arm_gate_bit, high))

    def _wait(self, seconds, *, cancellable=True):
        remaining = seconds
        while remaining > 0:
            if cancellable and self.should_cancel():
                raise InterruptedError("ARM bias setup cancelled.")
            interval = min(.1, remaining)
            self.sleep(interval)
            remaining -= interval

    def set_bias_mT(self, bias_mT):
        voltage = plan_arm_bias(bias_mT, self.cfg)
        with scope(self, Channel.ARM_BIAS, "bias") as operation_id:
            field_event(self, "request", FieldKind.ARM_BIAS, FieldPhase.REQUESTED, operation_id,
                        kind=ValueKind.REQUESTED, bias_mT=bias_mT)
            return self._apply_bias(voltage, bias_mT, operation_id)

    def _apply_bias(self, voltage, bias_mT, operation_id):
        try:
            self._set_bias_voltage(voltage)
        except Exception as exc:
            field_event(self, "fault", FieldKind.ARM_BIAS, FieldPhase.FAULT, operation_id,
                        ok=False, detail=str(exc))
            try:
                self.clear_bias()
            except Exception as cleanup:
                raise RuntimeError(f"{exc}; {cleanup}") from exc
            raise
        field_event(self, "result", FieldKind.ARM_BIAS, FieldPhase.HOLD if voltage > 0 else FieldPhase.RESET,
                    operation_id, kind=ValueKind.REQUESTED, bias_mT=bias_mT, ok=True,
                    detail="Bias writes acknowledged")

    def _set_bias_voltage(self, voltage):
        self._voltage(0)
        self._wait(.5)
        if voltage > 0:
            self._gate(False)
            self._wait(.5)
            self._voltage(voltage)
            self._wait(1)
        else:
            self.clear_bias()

    def clear_bias(self):
        if isinstance(self.controller, MccDaq):
            record = self.clear_bias_verified()
            if not record.safe_state_confirmed:
                raise RuntimeError(record.error)
            return
        with scope(self, Channel.ARM_BIAS, "bias_clear") as operation_id:
            if operation_id is not None:
                field_event(self, "clear_started", FieldKind.ARM_BIAS, FieldPhase.RESET, operation_id)
            self._clear_bias(operation_id)

    def _clear_bias(self, operation_id):
        self.bias_zero_confirmed = False
        try:
            self._voltage(0)
            self._wait(.5, cancellable=False)
            self.bias_zero_confirmed = True
            self._gate(True)
        except Exception as exc:
            field_event(self, "fault", FieldKind.ARM_BIAS, FieldPhase.FAULT, operation_id,
                        ok=False, detail=str(exc))
            raise RuntimeError(f"ARM bias cleanup failed: {exc}") from exc
        field_event(self, "clear_ack", FieldKind.ARM_BIAS, FieldPhase.RESET, operation_id,
                    kind=ValueKind.REQUESTED, bias_mT=0., detail="DAC-zero and gate-off writes acknowledged")

    def clear_bias_verified(self):
        """Zero the DAC, disconnect the active-low gate and read that gate back."""
        self.bias_zero_confirmed = False
        with scope(self, Channel.ARM_BIAS, "bias_off_verify") as operation_id:
            return self._verify_bias_off(operation_id)

    def _verify_bias_off(self, operation_id):
        errors, gate = [], None
        if not isinstance(self.controller, MccDaq) or self.controller.board != self.cfg.arm_board:
            raise ValueError('ARM off verification requires the original native MCC board.')
        try:
            self._clear_bias(operation_id)
        except Exception as exc:
            errors.append(str(exc))
        try:
            gate = self.controller.digital_input(self.cfg.arm_digital_port, self.cfg.arm_gate_bit)
            if gate != 1:
                raise RuntimeError('ARM active-low gate remains enabled.')
        except Exception as exc:
            errors.append(str(exc))
        record = ArmBiasOffRecord(uuid.uuid4().hex, asdict(self.cfg), gate, not errors,
                                  '; '.join(errors), datetime.now(timezone.utc).isoformat())
        self.last_off_record = record
        field_event(self, "fault" if errors else "off", FieldKind.ARM_BIAS,
                    FieldPhase.FAULT if errors else FieldPhase.OFF, operation_id, ok=not errors,
                    output_off_verified=not errors, detail="; ".join(errors))
        return record
