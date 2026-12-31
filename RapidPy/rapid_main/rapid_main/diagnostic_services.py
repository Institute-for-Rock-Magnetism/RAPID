"""Adapter-backed services used by diagnostic dialogs in rapid_main.

The VB6 application exposed SQUID, IRM/ARM and vacuum workflows through
separate forms that performed device I/O directly. In rapid_main these have
been converted into explicit backend services with deterministic no-comm
fallbacks so ownership and orchestration can be kept in-process.
"""
from __future__ import annotations

from .twin.model import (
    MoveMode,
    Axis, AxisSample, ChangerReading, Channel, FieldKind, FieldPhase, MotionPhase, MoveIntent,
    SquidReading, SusceptibilityReading, VacuumReading, ValueKind,
)
from .twin.producers import MotorFeedObserver, af_event, af_kind, emit, feed_for, field_event, scope, pin_epoch

import abc
from contextlib import ExitStack
import json
import random
import time
import math
import re
import threading
from datetime import datetime, timezone
import copy
from functools import wraps
from dataclasses import dataclass, asdict
from typing import Mapping, Protocol, runtime_checkable

from rapidpy_common.af_drive_cap import cap_guard, shortfall
from rapidpy_common.af_history import coil_calibration, run_observed
from rapidpy_common.af_readback_guard import AfCommissioningGuard, AfCommissioningSession, accepted_guard, simulate_guarded_peak
from rapidpy_common.relay_wiring import load_relay_wiring, require_confirmed_wiring
from rapidpy_common.hardware import (
    HardwareError,
    MotorAxisConfig,
    MotorSerialClient,
    MotorTelemetry,
    MotorControllerConfig,
    convert_pos_to_angle,
    convert_position_to_hole,
    sample_dropoff_position,
)
from rapid_main.config import (
    AfDemagConfig,
    IrmArmConfig,
    SquidConfig,
    SusceptibilityConfig,
    VacuumConfig,
    serial_port_key,
)
from rapid_main.communication_log import CommunicationEvent, CommunicationLogger
from rapid_main.dac import DacChannelConfig, DacCommandPlanner, DacVoltageCommand
from rapid_main.susceptibility_transport import (
    SusceptibilitySerialClient,
    SusceptibilityTransportConfig,
)

try:
    from rapidpy_common.adwin_af import (
        AdwinAFController,
        AdwinBoardConfig,
        AdwinCoilLimits,
        AdwinError,
        AdwinRampObserver,
        AdwinRampRequest,
        AdwinRampResult,
    )
except Exception:  # pragma: no cover - optional ADwin transport dependency
    AdwinAFController = None
    AdwinBoardConfig = None
    AdwinCoilLimits = None
    AdwinError = RuntimeError
    AdwinRampObserver = None
    AdwinRampRequest = None
    AdwinRampResult = None

try:
    from updown_control.app import (
        read_calibration_from_ini,
        SquidCalibration,
        SquidMomentReader,
        VacuumController,
    )
except Exception:  # pragma: no cover - optional import at runtime
    read_calibration_from_ini = None
    SquidCalibration = None
    SquidMomentReader = None
    VacuumController = None


_DEFAULT_SQUID_CALIBRATION = {
    "xcal": -3.410,
    "ycal": -3.470,
    "zcal": -2.516,
    "range_fact": 1.0e-5,
}


def _to_bool_connected(value: object) -> bool:
    """Read connection flags that may be a callable or direct property."""
    if callable(value):
        try:
            return bool(value())
        except TypeError:
            return True
    return bool(value)


def _coerce_squid_calibration(config: dict[str, float], fallback: dict[str, float]) -> object:
    """Create a SquidCalibration instance if available, otherwise store a dict.

    The returned type is intentionally broad because calibration metadata is not
    yet wired into the rest of the SQUID protocol path in this module.
    """
    calibration_dict = dict(fallback)
    if not isinstance(config, dict):
        return fallback
    calibration_dict.update(config)
    if SquidCalibration is None:
        return calibration_dict
    try:
        return SquidCalibration(**calibration_dict)
    except TypeError:
        return SquidCalibration()


class _SimpleSquidCalibration:
    __slots__ = ("xcal", "ycal", "zcal", "range_fact")

    def __init__(self, payload: dict[str, float]) -> None:
        self.xcal = float(payload.get("xcal", _DEFAULT_SQUID_CALIBRATION["xcal"]))
        self.ycal = float(payload.get("ycal", _DEFAULT_SQUID_CALIBRATION["ycal"]))
        self.zcal = float(payload.get("zcal", _DEFAULT_SQUID_CALIBRATION["zcal"]))
        self.range_fact = float(payload.get("range_fact", _DEFAULT_SQUID_CALIBRATION["range_fact"]))


def _ensure_squid_calibration(calibration: object) -> object:
    """Return a calibration object compatible with ``read_moment``."""
    if isinstance(calibration, _SimpleSquidCalibration):
        return calibration
    if isinstance(calibration, SquidCalibration):
        return calibration
    if isinstance(calibration, dict):
        return (
            SquidCalibration(**{**_DEFAULT_SQUID_CALIBRATION, **calibration})
            if SquidCalibration is not None
            else _SimpleSquidCalibration(calibration)
        )
    if calibration is None:
        return (
            SquidCalibration(**_DEFAULT_SQUID_CALIBRATION)
            if SquidCalibration is not None
            else _SimpleSquidCalibration(_DEFAULT_SQUID_CALIBRATION)
        )
    return _SimpleSquidCalibration(_DEFAULT_SQUID_CALIBRATION)


def _parse_irm_axis(axis: str) -> str:
    """Map user-facing axis labels into ADwin active-coil identifiers."""
    norm = (axis or "").strip().lower()
    if norm.startswith("z") or "up" in norm:
        return "axial"
    if norm.startswith("x") or norm.startswith("y"):
        return "transverse"
    raise ValueError(f"Unknown IRM/ARM axis '{axis}'.")


def _parse_ramp_seconds(label: str) -> float:
    label_text = (label or "").strip()
    norm = label_text.lower()
    if "10" in norm:
        return 10.0
    if "30" in norm:
        return 30.0
    if "60" in norm:
        return 60.0
    return 30.0


def _plan_irm_dac_command(
    field_mT: float,
    axis: str,
    cfg: IrmArmConfig | None = None,
) -> DacVoltageCommand:
    """Convert an IRM/ARM field request into an explicit DAC command."""

    cfg = cfg or IrmArmConfig()
    coil = _parse_irm_axis(axis)
    channel = DacChannelConfig(
        channel=0 if coil == "axial" else 1,
        name=f"IRM {coil}",
        minimum_v=0.0,
        maximum_v=float(cfg.irm_max_voltage),
        safe_v=0.0,
    )
    planner = DacCommandPlanner([channel])
    voltage_v = float(cfg.irm_voltage_intercept) + float(field_mT) * float(cfg.irm_voltage_slope)
    return planner.plan_write(channel.channel, voltage_v, purpose="irm-ramp")


def _field_mT_to_volts(
    field_mT: float,
    axis: str = "Z (up-axis)",
    cfg: IrmArmConfig | None = None,
) -> float:
    """Convert mT to a validated ADwin-compatible DAC voltage."""

    command = _plan_irm_dac_command(field_mT, axis, cfg)
    if not command.allowed:
        raise HardwareError(command.command_summary)
    return command.voltage_v


def validate_irm_request(field_mT: float, axis: str, steps: int, cfg: IrmArmConfig) -> None:
    """Validate the entire ramp before configuration changes or actuator calls."""
    field = float(field_mT)
    if not math.isfinite(field) or field < 0:
        raise ValueError("IRM field must be finite and non-negative; backfield requires a polarity adapter.")
    if int(steps) != steps or int(steps) < 1:
        raise ValueError("IRM ramp steps must be a positive integer.")
    # Check both ends: a negative calibration slope can make a later ramp
    # invalid after an earlier ramp has already energized the coil.
    _field_mT_to_volts(field / int(steps), axis, cfg)
    _field_mT_to_volts(field, axis, cfg)


def validate_arm_request(peak_af_mT: float, bias_mT: float, steps: int, cfg: IrmArmConfig) -> None:
    peak, bias = float(peak_af_mT), float(bias_mT)
    if not math.isfinite(peak) or peak < 0 or not math.isfinite(bias):
        raise ValueError("ARM peak and bias must be finite, with a non-negative peak.")
    if int(steps) != steps or int(steps) < 1:
        raise ValueError("ARM steps must be a positive integer.")
    from .arm_bias import plan_arm_bias
    plan_arm_bias(bias, cfg)


def _adwin_event_payload(action: str, **values: object) -> str:
    """Return a stable, single-line ADwin request/result evidence payload."""

    return json.dumps(
        {"action": str(action), **values},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _adwin_ramp_request_payload(request: object) -> str:
    return _adwin_event_payload(
        "run_ramp",
        active_coil=str(getattr(request, "active_coil", "")),
        hold_ms=int(getattr(request, "hold_ms", 0)),
        io_rate_hz=float(getattr(request, "io_rate_hz", 0.0)),
        monitor_peak_voltage=float(getattr(request, "peak_monitor_voltage", 0.0)),
        noise_level=int(getattr(request, "noise_level", 0)),
        ramp_down_mode=int(getattr(request, "ramp_down_mode", 0)),
        ramp_mode=int(getattr(request, "ramp_mode", 0)),
        ramp_peak_voltage=float(getattr(request, "ramp_peak_voltage", 0.0)),
        sine_freq_hz=float(getattr(request, "sine_freq_hz", 0.0)),
        slope_down=float(getattr(request, "slope_down", 0.0)),
        slope_up=float(getattr(request, "slope_up", 0.0)),
    )


def _adwin_ramp_result_payload(result: object) -> str:
    return _adwin_event_payload(
        "run_ramp_result",
        down_slope_vps=float(getattr(result, "down_slope_vps")),
        down_start=int(getattr(result, "down_start")),
        in_count=int(getattr(result, "in_count")),
        monitor_peak_v=float(getattr(result, "monitor_peak_v")),
        out_count=int(getattr(result, "out_count")),
        points_per_period=float(getattr(result, "points_per_period")),
        ramp_peak_v=float(getattr(result, "ramp_peak_v")),
        timestep_s=float(getattr(result, "timestep_s")),
        up_count=int(getattr(result, "up_count")),
    )


def _verify_adwin_controller(controller: object, *, label: str) -> int:
    """Verify a live ADwin board without issuing a treatment or relay command."""

    test_version = getattr(controller, "test_version", None)
    if not callable(test_version):
        raise HardwareUnavailableError(f"{label} controller has no readiness probe.")
    # ADwin's Test_Version returns 0 for a booted, reachable board. The
    # controller raises for a board that is unreachable or not booted.
    return int(test_version())


#: Marker stamped on every simulated payload, log line, UI label, and file so a
#: simulated run can never be mistaken for hardware evidence.
SIMULATION_MARKER = "SIMULATED"
SIMULATION_STATEMENT = (
    "SIMULATED RUN - synthetic values from a no-communication backend. "
    "Not hardware evidence and not valid for production measurement."
)


class DiagnosticContractError(RuntimeError):
    """Raised when a diagnostic backend fails a command."""


class HardwareUnavailableError(DiagnosticContractError):
    """Raised when a hardware-mode backend cannot be constructed.

    Hardware mode must fail closed: a missing package, driver, port,
    calibration, adapter, or connection blocks preflight instead of quietly
    substituting a simulator.
    """


class UnavailableBackend:
    """Placeholder for a hardware backend that could not be constructed.

    This is deliberately **not** a simulator. It never produces a reading, it
    reports the real construction error, and every action raises. It exists so
    a diagnostics window can still open and show why the device is missing.
    """

    simulated = False

    def __init__(self, name: str, reason: str) -> None:
        self._name = str(name)
        self._reason = str(reason)

    @property
    def name(self) -> str:
        return self._name

    @property
    def reason(self) -> str:
        return self._reason

    def is_connected(self) -> bool:
        return False

    def is_available(self) -> bool:
        return False

    def status(self) -> str:
        return f"{self._name} unavailable: {self._reason}"

    def available_axes(self) -> tuple[str, ...]:
        return ()

    def __getattr__(self, item: str):
        if item.startswith("_"):
            raise AttributeError(item)

        def _refuse(*args: object, **kwargs: object):
            del args, kwargs
            raise HardwareUnavailableError(f"{self._name} unavailable: {self._reason}")

        return _refuse


def build_backend_or_unavailable(name: str, factory, /, *args, **kwargs):
    """Build a hardware backend, or return an explicit unavailable placeholder.

    Used by long-lived UI surfaces that must open even when a device is
    missing. Queue and measurement paths call the factories directly so the
    failure blocks preflight.
    """

    try:
        return factory(*args, **kwargs)
    except HardwareUnavailableError as exc:
        return UnavailableBackend(name, str(exc))


@dataclass(frozen=True)
class DiagnosticStatusLine:
    name: str
    connected: bool
    simulated: bool
    status: str
    fault: bool = False
    fault_reason: str = ""

    @property
    def level(self) -> str:
        if self.fault:
            return "ERROR"
        if self.simulated or not self.connected:
            return "WARNING"
        return "INFO"

    def format_for_console(self) -> str:
        mode = "simulated" if self.simulated else "hardware"
        state = "connected" if self.connected else "disconnected"
        suffix = f" fault={self.fault_reason}" if self.fault_reason else ""
        return f"{self.name}: {state}, {mode}, status={self.status}{suffix}"


def read_backend_status(name: str, backend: object) -> DiagnosticStatusLine:
    connected = False
    simulated = bool(getattr(backend, "simulated", False))
    status = ""
    fault = False
    fault_reason = ""

    try:
        connected = bool(backend.is_connected())  # type: ignore[attr-defined]
    except Exception as exc:
        fault = True
        fault_reason = f"connection read failed: {exc}"

    try:
        status = str(backend.status())  # type: ignore[attr-defined]
    except Exception as exc:
        fault = True
        status = "status unavailable"
        fault_reason = f"{fault_reason}; status read failed: {exc}".strip("; ")

    return DiagnosticStatusLine(
        name=str(name),
        connected=connected,
        simulated=simulated,
        status=status or "status unavailable",
        fault=fault,
        fault_reason=fault_reason,
    )


def collect_diagnostic_status(backends: Mapping[str, object]) -> list[DiagnosticStatusLine]:
    return [read_backend_status(name, backend) for name, backend in backends.items()]


@runtime_checkable
class VacuumBackend(Protocol):
    def is_connected(self) -> bool:
        ...

    def read_pressure(self) -> float:
        """Return current chamber pressure in mTorr."""
        ...

    def set_pump(self, on: bool) -> None:
        """Enable/disable pump control."""
        ...

    def is_pump_on(self) -> bool:
        ...

    def status(self) -> str:
        """Optional status text for UI display."""
        ...


@dataclass(frozen=True)
class VacuumSnapshot:
    pressure_mtorr: float | None
    pump_on: bool
    connected: bool
    status: str
    fault: bool
    fault_reason: str


def read_vacuum_snapshot(
    backend: VacuumBackend,
    *,
    warn_threshold: float,
) -> VacuumSnapshot:
    """Read vacuum state once and classify pressure/readback faults."""
    connected = False
    pump_on = False
    status = ""
    pump_error = ''
    pressure_available = None

    def observed(**values):
        snapshot = VacuumSnapshot(**values)
        emit(backend, "snapshot", lambda stamp: VacuumReading(
            stamp, connected=snapshot.connected, pump_on=None if pump_error else snapshot.pump_on,
            pressure_mtorr=snapshot.pressure_mtorr, fault=snapshot.fault,
            detail=snapshot.fault_reason or snapshot.status, pressure_telemetry_available=pressure_available,
        ))
        return snapshot

    try:
        connected = bool(backend.is_connected())
    except Exception as exc:
        status = f"Connection status unavailable: {exc}"
    try:
        pump_on = bool(backend.is_pump_on())
    except Exception as exc:
        pump_error = str(exc) or type(exc).__name__
        status = f"{status}; pump status unavailable: {exc}".strip("; ")
    try:
        backend_status = str(backend.status())
        status = f"{status}; {backend_status}".strip("; ")
    except Exception as exc:
        status = f"{status}; backend status unavailable: {exc}".strip("; ")

    if not connected:
        return observed(
            pressure_mtorr=None,
            pump_on=pump_on,
            connected=False,
            status=status or "Vacuum backend is disconnected",
            fault=True,
            fault_reason="Vacuum controller is not connected.",
        )

    if pump_error:
        return observed(pressure_mtorr=None, pump_on=False, connected=True, status=status,
                              fault=True, fault_reason='Vacuum output state is unverified: ' + pump_error)
    threshold = max(0.0, float(warn_threshold))
    pressure_telemetry_available = bool(
        getattr(backend, "pressure_telemetry_available", True)
    )
    pressure_available = pressure_telemetry_available
    if not pressure_telemetry_available:
        if not pump_on:
            return observed(
                pressure_mtorr=None,
                pump_on=False,
                connected=True,
                status=status or "Vacuum pump is off",
                fault=True,
                fault_reason="Vacuum pump is off and pressure telemetry is unavailable.",
            )
        if threshold > 0.0:
            return observed(
                pressure_mtorr=None,
                pump_on=True,
                connected=True,
                status=status or "Command-only vacuum controller",
                fault=True,
                fault_reason=(
                    "The connected legacy vacuum controller has no pressure telemetry. "
                    "Configure a live pressure adapter, or explicitly set the warning "
                    "threshold to 0 mTorr for accepted command-only operation."
                ),
            )
        return observed(
            pressure_mtorr=None,
            pump_on=True,
            connected=True,
            status=(status + "; command-only mode explicitly enabled").strip("; "),
            fault=False,
            fault_reason="",
        )

    try:
        pressure = float(backend.read_pressure())
    except Exception as exc:
        return observed(
            pressure_mtorr=None,
            pump_on=pump_on,
            connected=connected,
            status=status or "Vacuum status unavailable",
            fault=True,
            fault_reason=f"Vacuum pressure read failed: {exc}",
        )

    if threshold > 0.0 and pressure > threshold:
        return observed(
            pressure_mtorr=pressure,
            pump_on=pump_on,
            connected=connected,
            status=status or "Vacuum pressure above threshold",
            fault=True,
            fault_reason=f"Vacuum pressure {pressure:.3f} mTorr exceeds {threshold:.3f} mTorr threshold.",
        )

    return observed(
        pressure_mtorr=pressure,
        pump_on=pump_on,
        connected=connected,
        status=status or "Vacuum ready",
        fault=False,
        fault_reason="",
    )


def require_vacuum_ready(
    backend: VacuumBackend,
    *,
    warn_threshold: float,
) -> VacuumSnapshot:
    """Return a snapshot or raise when vacuum state is unsafe for automation."""
    snapshot = read_vacuum_snapshot(backend, warn_threshold=warn_threshold)
    if snapshot.fault:
        raise DiagnosticContractError(snapshot.fault_reason)
    return snapshot


@runtime_checkable
class IrmArmBackend(Protocol):
    def is_connected(self) -> bool:
        ...

    def apply_irm(self, *, max_field_mT: float, axis: str, ramp_label: str, steps: int) -> str:
        """Run IRM routine and return a short status string."""
        ...

    def apply_arm(self, *, peak_af_mT: float, bias_mT: float, steps: int | None = None) -> str:
        """Run ARM routine and return a short status string."""
        ...

    def reset_field(self) -> str:
        """Reset magnetisation field command path."""
        ...

    def status(self) -> str:
        ...


@dataclass(frozen=True)
class AfDemagCommand:
    label: str
    field_mT: float
    ramp_label: str
    sine_freq_hz: float
    settle_s: float
    tumble: bool
    tumble_pause_s: float
    ramp_peak_voltage: float
    monitor_peak_voltage: float
    calibrated_ramp: object | None = None


@runtime_checkable
class AfDemagBackend(Protocol):
    def is_connected(self) -> bool:
        ...

    def apply_af(self, command: AfDemagCommand) -> str:
        """Apply an AF demagnetization command and return operator status text."""
        ...

    def reset_field(self) -> str:
        """Return AF hardware to a safe relay/field state."""
        ...

    def status(self) -> str:
        ...


def plan_af_demag_command(
    label: str,
    cfg: AfDemagConfig | None = None,
) -> AfDemagCommand:
    """Convert an AF label/config into an explicit treatment command."""
    cfg = cfg or AfDemagConfig()
    _prefix, field_mT, _bias = _parse_af_label(label)
    target_mT = float(field_mT if field_mT is not None else cfg.peak)
    if cfg.calibration_source and cfg.enabled:
        from .af_treatment import plan_calibrated_af_ramp
        ramp = plan_calibrated_af_ramp(label, target_mT, "axial", cfg)
        return AfDemagCommand(str(label), target_mT, str(cfg.ramp_speed), ramp.frequency_hz,
                              ramp.hold_ms / 1000, bool(cfg.tumble), float(cfg.tumble_pause),
                              ramp.ramp_peak_v, ramp.monitor_peak_v, ramp)
    if not math.isfinite(target_mT) or target_mT < 0.0:
        raise DiagnosticContractError(f"AF field must be finite and non-negative: {label}")
    reference_peak = float(cfg.peak)
    if not math.isfinite(reference_peak) or reference_peak <= 0:
        raise DiagnosticContractError("AF reference peak must be finite and positive.")
    if target_mT > reference_peak:
        raise DiagnosticContractError(f"AF field {target_mT:g} mT exceeds configured peak {reference_peak:g} mT.")
    if any(not math.isfinite(float(value)) or float(value) < 0 for value in (cfg.settle, cfg.tumble_pause)):
        raise DiagnosticContractError("AF settling and tumble delay must be finite and non-negative.")

    ramp_hz = _parse_af_ramp_hz(cfg.ramp_speed)
    ramp_peak_voltage = min(10.0, max(0.0, target_mT / reference_peak * 10.0))
    monitor_peak_voltage = ramp_peak_voltage * 0.5
    return AfDemagCommand(
        label=str(label),
        field_mT=target_mT,
        ramp_label=str(cfg.ramp_speed),
        sine_freq_hz=ramp_hz,
        settle_s=max(0.0, float(cfg.settle)),
        tumble=bool(cfg.tumble),
        tumble_pause_s=max(0.0, float(cfg.tumble_pause)),
        ramp_peak_voltage=ramp_peak_voltage,
        monitor_peak_voltage=monitor_peak_voltage,
    )


def _parse_af_label(label: str) -> tuple[str, float | None, None]:
    from .treatment_labels import parse_field_treatment
    try:
        request = parse_field_treatment(label)
        if request.family not in {"AFMAX", "AFZ", "AF"}: raise ValueError("Not AF.")
    except ValueError as exc:
        raise DiagnosticContractError(f"Invalid AF treatment label: {label!r}") from exc
    return request.family, request.field_mT, None


def _parse_af_ramp_hz(label: str) -> float:
    text = (label or "").strip().lower()
    match = re.search(r"(\d+(?:\.\d+)?)\s*hz", text)
    if match:
        return max(0.1, float(match.group(1)))
    if "slow" in text:
        return 3.0
    if "fast" in text:
        return 15.0
    return 8.0


@runtime_checkable
class SquidBackend(Protocol):
    def is_connected(self) -> bool:
        ...

    def test_connection(self) -> bool:
        ...

    def disconnect(self) -> None:
        ...

    def status(self) -> str:
        ...

    def read_squid(self) -> tuple[float, float, float]:
        ...

    def read_susceptibility(self) -> float:
        ...


@runtime_checkable
class SusceptibilityBackend(Protocol):
    @property
    def simulated(self) -> bool:
        ...

    def is_connected(self) -> bool:
        ...

    def test_connection(self) -> bool:
        ...

    def disconnect(self) -> None:
        ...

    def status(self) -> str:
        ...

    def zero(self) -> str:
        ...

    def measure(self) -> float:
        ...

    def communication_events(self) -> tuple[CommunicationEvent, ...]:
        ...


@dataclass(frozen=True)
class SquidSnapshot:
    connected: bool
    status: str
    fault: bool
    fault_reason: str


def read_squid_snapshot(backend: SquidBackend) -> SquidSnapshot:
    """Read SQUID communication state without taking a measurement sample."""
    connected = False
    status = ""
    try:
        connected = bool(backend.is_connected())
    except Exception as exc:
        return SquidSnapshot(
            connected=False,
            status="SQUID connection status unavailable",
            fault=True,
            fault_reason=f"SQUID connection status unavailable: {exc}",
        )

    try:
        status = str(backend.status())
    except Exception as exc:
        status = f"SQUID status unavailable: {exc}"

    if not connected:
        reason = status or "SQUID transport is not connected."
        if "not connected" not in reason.lower() and "disconnected" not in reason.lower():
            reason = f"SQUID transport is not connected: {reason}"
        return SquidSnapshot(
            connected=False,
            status=status or "SQUID transport is not connected",
            fault=True,
            fault_reason=reason,
        )

    return SquidSnapshot(
        connected=True,
        status=status or "SQUID connected",
        fault=False,
        fault_reason="",
    )


def require_squid_ready(backend: SquidBackend) -> SquidSnapshot:
    """Return SQUID communication state or raise before unsafe automation."""
    snapshot = read_squid_snapshot(backend)
    if snapshot.fault:
        raise DiagnosticContractError(snapshot.fault_reason)
    return snapshot


class _BaseBackend(abc.ABC):
    def set_twin_feed(self, feed):
        self._twin_feed = feed

    def __init__(self, *, simulated: bool = True) -> None:
        self._simulated = bool(simulated)

    @property
    def simulated(self) -> bool:
        return self._simulated


@dataclass
class _VacuumPhysicsState:
    pump_on: bool
    pressure_mtorr: float
    ambient_pressure_mtorr: float = 120.0
    last_update: float = 0.0

    def __post_init__(self) -> None:
        if self.last_update <= 0:
            self.last_update = time.monotonic()


class VacuumNoCommBackend(_BaseBackend, VacuumBackend):
    """Deterministic no-comm simulator for vacuum diagnostics."""

    def __init__(self, cfg: VacuumConfig | None = None) -> None:
        super().__init__(simulated=True)
        cfg = cfg or VacuumConfig()
        target = max(cfg.target_pressure, 0.05)
        self._cfg = cfg
        now = time.monotonic()
        self._state = _VacuumPhysicsState(
            pump_on=bool(cfg.auto_pump),
            pressure_mtorr=cfg.target_pressure if cfg.target_pressure > 0 else 5.0,
            # Below the limit: resting on it, the jitter alone would raise a fault.
            ambient_pressure_mtorr=.9 * max(cfg.warn_threshold, 20.0),
            last_update=now,
        )
        self._rng = random.Random(0xA11)

    def is_connected(self) -> bool:
        return True

    def status(self) -> str:
        return "No-comm simulation" if self._simulated else "Vacuum connected"

    def set_pump(self, on: bool) -> None:
        self._state.pump_on = bool(on)
        emit(self, "pump_status", lambda stamp: VacuumReading(stamp, connected=True, pump_on=self._state.pump_on))

    def is_pump_on(self) -> bool:
        return bool(self._state.pump_on)

    def read_pressure(self) -> float:
        now = time.monotonic()
        elapsed = max(0.0, now - self._state.last_update)
        self._state.last_update = now

        target = self._cfg.target_pressure if self._state.pump_on else self._state.ambient_pressure_mtorr
        delta = target - self._state.pressure_mtorr
        if abs(delta) > 0.0001:
            # 1st-order relaxation keeps pressure traces stable.
            tau = max(self._cfg.poll_interval, 1.0)
            blend = min(1.0, elapsed / (tau * 1.5))
            self._state.pressure_mtorr += delta * blend

        jitter = self._rng.uniform(-0.08, 0.08)
        return max(0.001, float(self._state.pressure_mtorr) + jitter)


class IrmArmNoCommBackend(_BaseBackend, IrmArmBackend):
    """No-comm IRM / ARM simulator used by rapid_main when no dedicated hardware API is attached."""

    def __init__(self, cfg: IrmArmConfig | None = None) -> None:
        super().__init__(simulated=True)
        self._cfg = cfg or IrmArmConfig()
        self._status = "No-comm IRM/ARM simulator"

    def is_connected(self) -> bool:
        return True

    def status(self) -> str:
        return self._status

    def apply_irm(self, *, max_field_mT: float, axis: str, ramp_label: str, steps: int) -> str:
        self._cfg.irm_max_field = max(float(max_field_mT), 0.0)
        self._cfg.irm_axis = axis or self._cfg.irm_axis
        self._cfg.irm_ramp = ramp_label or self._cfg.irm_ramp
        self._cfg.irm_steps = max(1, int(steps))
        self._status = (
            f"IRM requested: {self._cfg.irm_max_field:.2f} mT on {self._cfg.irm_axis}, "
            f"{self._cfg.irm_steps} steps ({self._cfg.irm_ramp})."
        )
        with scope(self, Channel.IRM, "simulation_irm", child=True) as operation_id:
            field_event(self, "request", FieldKind.IRM, FieldPhase.REQUESTED, operation_id, kind=ValueKind.REQUESTED,
                        target_mT=self._cfg.irm_max_field, coil=self._cfg.irm_axis)
        return self._status

    def apply_arm(self, *, peak_af_mT: float, bias_mT: float, steps: int | None = None) -> str:
        self._cfg.arm_peak_af = max(float(peak_af_mT), 0.0)
        self._cfg.arm_bias = float(bias_mT)
        if steps is not None:
            self._cfg.irm_steps = max(1, int(steps))
        self._status = (
            f"ARM requested: peak {self._cfg.arm_peak_af:.2f} mT, bias {self._cfg.arm_bias:.3f} mT."
        )
        with scope(self, Channel.ARM_BIAS, "simulation_arm", child=True) as operation_id:
            field_event(self, "request", FieldKind.ARM_BIAS, FieldPhase.REQUESTED, operation_id,
                        kind=ValueKind.REQUESTED, bias_mT=self._cfg.arm_bias)
        with scope(self, Channel.AF_AXIAL, "simulation_arm_af", child=True) as operation_id:
            field_event(self, "request", FieldKind.AF_AXIAL, FieldPhase.REQUESTED, operation_id,
                        kind=ValueKind.REQUESTED, target_mT=self._cfg.arm_peak_af)
        return self._status

    def reset_field(self) -> str:
        self._status = "IRM / ARM field reset command issued."
        return self._status


class AfDemagNoCommBackend(_BaseBackend, AfDemagBackend):
    """No-comm AF demagnetizer backend that records explicit treatment commands."""

    def __init__(self, cfg: AfDemagConfig | None = None) -> None:
        super().__init__(simulated=True)
        self._cfg = cfg or AfDemagConfig()
        self.commands: list[AfDemagCommand] = []
        self._status = "No-comm AF demagnetizer simulator"

    def is_connected(self) -> bool:
        return True

    def apply_af(self, command: AfDemagCommand) -> str:
        if command.calibrated_ramp is not None:
            ramp = command.calibrated_ramp
            guard = accepted_guard(asdict(self._cfg), ramp.coil, ramp.frequency_hz)
            if not isinstance(guard, AfCommissioningGuard):
                simulate_guarded_peak(guard, ramp.ramp_peak_v)
        elif self._cfg.enabled:
            raise HardwareError("Accepted axial AF drive calibration is required to simulate an armed ramp.")
        self.commands.append(command)
        self._status = (
            f"AF requested: {command.field_mT:.3g} mT, "
            f"{command.sine_freq_hz:.3g} Hz, settle {command.settle_s:.3g} s."
        )
        field = af_kind(command.calibrated_ramp.coil) if command.calibrated_ramp is not None else FieldKind.AF_AXIAL
        with scope(self, Channel[field.name], "simulation_af", child=True) as operation_id:
            field_event(self, "request", field, FieldPhase.REQUESTED, operation_id, kind=ValueKind.REQUESTED,
                        target_mT=command.field_mT)
        return self._status

    def reset_field(self) -> str:
        self._status = "AF field reset command issued."
        return self._status

    def status(self) -> str:
        return self._status


class AfDemagBackendAdapter(_BaseBackend, AfDemagBackend):
    """ADwin-backed AF demagnetizer treatment backend."""

    _wiring_lock = threading.Lock()

    def __init__(
        self,
        cfg: AfDemagConfig | None = None,
        *,
        controller: object | None = None,
        thermal=None,
        ramp_observer: AdwinRampObserver | None = None,
    ) -> None:
        super().__init__(simulated=False)
        self._cfg = cfg or AfDemagConfig()
        self._communication_logger = CommunicationLogger(
            "ADWIN_AF", port=f"board:{int(self._cfg.board) or 1}", max_payload_chars=2048
        )
        self._controller = controller
        self._last_result = None
        self._status = "AF ADwin backend not connected"
        self._wiring_owner = threading.current_thread()
        self.history_warning = None
        self.commissioning = AfCommissioningSession()
        self._ramp_xml = []
        self._halt_check = None
        self._ramp_observer = ramp_observer
        from .af_thermal import AfThermalProtection
        self._thermal = thermal if thermal is not None else AfThermalProtection(
            self._cfg, notify=self._communication_logger.info)
        self._connect()

    def _connect(self) -> None:
        if self._controller is None and AdwinAFController is None:
            raise HardwareUnavailableError("AF ADwin classes are unavailable on this host.")
        try:
            if self._controller is None:
                board = AdwinBoardConfig.for_station(board_num=int(self._cfg.board) or 1,
                                         ramp_dac_chan=self._cfg.ramp_dac_chan,
                                         monitor_adc_chan=self._cfg.monitor_adc_chan,
                                         legacy=asdict(self._cfg))
                for name in ("bin_folder", "boot_file", "process_file"):
                    if getattr(self._cfg, name):
                        setattr(board, name, getattr(self._cfg, name))
                limits = AdwinCoilLimits()
                if self._cfg.calibration_source:
                    limits = AdwinCoilLimits(self._cfg.axial_ramp_max_v, self._cfg.axial_monitor_max_v,
                                            self._cfg.transverse_ramp_max_v, self._cfg.transverse_monitor_max_v)
                self._controller = AdwinAFController(board=board, limits=limits)
            version = _verify_adwin_controller(self._controller, label="AF")
        except Exception as exc:
            self._controller = None
            self._status = f"AF ADwin backend unavailable: {exc}"
            raise HardwareUnavailableError(self._status) from exc
        self._status = f"AF ADwin backend connected (version probe {version})"
        self._history_firmware = version

    def communication_events(self) -> tuple[CommunicationEvent, ...]:
        return tuple(self._communication_logger.transcript.events)

    def is_connected(self) -> bool:
        return self._controller is not None

    def apply_af(self, command: AfDemagCommand) -> str:
        if command.calibrated_ramp is None:
            raise HardwareError("Live field-based AF requires accepted coil calibration; use AF Tuner for an explicit voltage/clip test.")
        return self.apply_calibrated_af(command.calibrated_ramp)

    def apply_calibrated_af(self, ramp) -> str:
        self.apply_calibrated_af_result(ramp)
        return self._status

    def set_af_admission(self, predicate):
        self._af_admission = predicate

    def require_af_admission(self, coil, *, station_token=None):
        self.require_relay_wiring()
        admission = getattr(self, "_af_admission", None)
        if admission is not None:
            reason = admission(coil, station_token=station_token)
            if reason:
                raise HardwareError(reason)

    def require_relay_wiring(self, *, reload_if_idle=True):
        try:
            with self._wiring_lock:
                board = getattr(self._controller, "board", None)
                if isinstance(self._controller, AdwinAFController) and reload_if_idle:
                    self._controller.reload_confirmed_wiring()
                elif isinstance(board, AdwinBoardConfig):
                    board.require_confirmed_wiring()
                else:
                    require_confirmed_wiring(load_relay_wiring(asdict(self._cfg)))
        except (ValueError, AdwinError) as exc:
            raise HardwareError(str(exc)) from exc

    @pin_epoch
    def apply_calibrated_af_result(self, ramp, *, capture_monitor_peak: bool = False,
                                   station_token=None, history_operation="treatment") -> AdwinRampResult:
        if self._controller is None or AdwinRampRequest is None:
            raise HardwareError("AF ADwin backend is not connected.")
        from .af_treatment import plan_calibrated_af_ramp
        verified = plan_calibrated_af_ramp(ramp.label, ramp.field_mT, ramp.coil, self._cfg)
        if verified != ramp:
            raise HardwareError("AF calibration changed after treatment planning; rebuild the plan.")
        return self._apply_verified_ramp(
            ramp, cancelled=self._halt_check, capture_monitor_peak=capture_monitor_peak, station_token=station_token,
            history_operation=history_operation,
        )

    def _apply_verified_ramp(self, ramp, *, cancelled, capture_monitor_peak: bool = False,
                             station_token=None, history_operation="treatment") -> AdwinRampResult:
        self.require_af_admission(ramp.coil, station_token=station_token)
        request = self.calibrated_ramp_request(ramp)
        payload = _adwin_ramp_request_payload(request)
        self._communication_logger.sent(payload, detail=f"AF treatment {ramp.label}; coil={ramp.coil}; calibration={ramp.calibration_source}")
        options = {"should_cancel": cancelled} if cancelled is not None else {}
        if capture_monitor_peak:
            options["capture_monitor_peak"] = True
        try:
            result = self._run_observed_ramp(
                request, ramp.field_mT, field=f"{ramp.field_mT:g} mT",
                history_operation=history_operation, **options,
            )
            self._last_result = result
            result_payload = _adwin_ramp_result_payload(result)
        except Exception as exc:
            self._status = f"AF treatment failed: {exc}"
            self._communication_logger.error(f"AF treatment {ramp.label} failed: {exc}", payload=payload)
            raise
        self._communication_logger.received(result_payload, detail=f"AF treatment {ramp.label} completed")
        self._status = (
            f"AF completed: {ramp.field_mT:.3g} mT on {ramp.coil}, "
            f"{ramp.frequency_hz:.3g} Hz."
        )
        return result

    @staticmethod
    def calibrated_ramp_request(ramp):
        return AdwinRampRequest(
            slope_up=ramp.slope_up_vps,
            slope_down=ramp.slope_down_vps,
            peak_monitor_voltage=ramp.monitor_peak_v,
            sine_freq_hz=ramp.frequency_hz,
            ramp_peak_voltage=ramp.ramp_peak_v,
            active_coil=ramp.coil,
            ramp_mode=ramp.ramp_mode,
            hold_ms=ramp.hold_ms,
            ramp_down_mode=1,
            io_rate_hz=ramp.io_rate_hz,
            noise_level=5,
        )
    @pin_epoch
    def _run_observed_ramp(self, request, target_mT, **options):
        # The modeled start includes thermal gating and ADwin initialization.
        with scope(self, Channel[af_kind(request.active_coil).name], "af_ramp") as operation_id:
            af_event(self, "request", request, FieldPhase.REQUESTED, operation_id,
                     kind=ValueKind.REQUESTED, target_mT=target_mT)
            af_event(self, "start", request, FieldPhase.UP, operation_id,
                     kind=ValueKind.MODELLED, detail="Entered AF adapter", target_mT=target_mT)
            try:
                result = self._run_protected_ramp(request, commanded_peak_mT=target_mT, **options)
            except Exception as exc:
                af_event(self, "fault", request, FieldPhase.FAULT, operation_id, ok=False, detail=str(exc))
                raise
            af_event(self, "result", request, FieldPhase.DOWN, operation_id, result=result, ok=True,
                     target_mT=target_mT, monitor_captured=options.get("capture_monitor_peak", False))
            return result

    def set_halt_check(self, check) -> None:
        self._halt_check = check

    def cooling(self):
        return self._thermal.cooling()

    def verify_cooler_off(self):
        self._thermal.verify_cooler_off()

    def recover_cooler(self):
        self._thermal.recover_cooler()

    def _run_protected_ramp(self, request, *, field="", commanded_peak_mT=None, history_operation="treatment", **options):
        self.require_relay_wiring()
        if self._cfg.ramp_dac_chan != 1:
            raise HardwareError("The shipped native AF process requires DAC 1 for verified safe zero.")
        cancelled = options.get("should_cancel")
        if cancelled is not None and cancelled():
            raise InterruptedError("AF ramp cancelled before cooling.")
        if self._ramp_observer is not None:
            options["observer"] = self._ramp_observer
        guard = self.validate_ramp_guard(request)
        with self.cooling():
            self._thermal.wait_before_ramp(cancelled)
            result = run_observed(
                self._controller, self._controller.run_ramp, request, source="rapid_main", operation=history_operation,
                firmware_version=self._history_firmware, commanded_peak_mT=commanded_peak_mT,
                calibration=lambda: self._history_calibration(request.active_coil),
                warning=self._report_history_warning, guard=guard,
                capture_waveform=history_operation != "clean_coils", **options,
            )
        problem = shortfall(request, result, guard)
        if problem:
            raise HardwareError(problem)
        times = getattr(self._controller, "last_ramp_times", None)
        if isinstance(times, tuple) and len(times) == 2:
            from .legacy_reports import af_ramp_xml
            try:
                self._ramp_xml.append(af_ramp_xml(request, result, self._controller.board, self._controller.limits,
                                                 started=times[0], ended=times[1], field=field, successful=True))
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                self._communication_logger.error(f"AF ramp XML could not be recorded: {exc}")
        return result

    def validate_ramp_guard(self, request, confirm=None):
        guard = self.admit_ramp_guard(request.active_coil, request.sine_freq_hz, confirm)
        limit_v = getattr(self._cfg, f"{request.active_coil}_ramp_max_v")
        guard = cap_guard(guard, request, limit_v)
        guard.register_limits(request, limit_v)
        return guard

    def admit_ramp_guard(self, coil, frequency_hz, confirm=None):
        self.require_relay_wiring()
        config = asdict(self._cfg)
        board = getattr(self._controller, "board", None)
        if isinstance(board, AdwinBoardConfig):
            config.update(axial_relay_mask=board.axial_relay_mask, transverse_relay_mask=board.trans_relay_mask)
        guard = accepted_guard(config, coil, frequency_hz, session=self.commissioning)
        if isinstance(guard, AfCommissioningGuard):
            guard.require_acknowledgement(confirm)
        return guard

    def _history_calibration(self, coil):
        if self._cfg.calibration_source and getattr(self._cfg, f"{coil}_calibrated", False):
            return coil_calibration(self._cfg.calibration_source, getattr(self._cfg, f"{coil}_calibration"))
        return None

    def _report_history_warning(self, message):
        self._communication_logger.info(message)
        if self.history_warning is not None:
            self.history_warning(message)

    def ramp_xml_entries(self):
        return tuple(self._ramp_xml)

    @pin_epoch
    def run_field_calibration_point(
        self, coil, drive_v, *, cancelled, expected_request: AdwinRampRequest | None = None,
    ) -> AdwinRampResult:
        if self._controller is None:
            raise HardwareError("AF ADwin backend is not connected.")
        from .af_treatment import plan_af_calibration_ramp

        request = plan_af_calibration_ramp(coil, drive_v, self._cfg)
        if expected_request is not None and request != expected_request:
            raise HardwareError("AF settings changed after fixed-drive planning; rebuild the plan.")
        self._communication_logger.sent(_adwin_ramp_request_payload(request), detail=f"AF calibration · {coil}")
        try:
            result = self._run_observed_ramp(request, None, should_cancel=cancelled, capture_monitor_peak=True,
                                             history_operation="field_calibration")
            self._communication_logger.received(_adwin_ramp_result_payload(result), detail=f"AF calibration · {coil}")
        except Exception as exc:
            self._communication_logger.error(f"AF calibration failed: {exc}")
            raise
        return result

    def recover_field(self) -> str:
        if self._controller is None:
            raise HardwareError("AF ADwin backend is not connected.")
        try:
            self._reset_observed(lambda: self._controller.recover_safe_field(), verify_dac=True)
        finally:
            if not self._thermal.cooler_active and not self._thermal.cooler_run_owned:
                self._thermal.verify_cooler_off()
        self._status = "AF processes stopped, ramp output zeroed and relay clear verified."
        self._communication_logger.info(self._status)
        return self._status

    def reset_field(self) -> str:
        if self._controller is None or not hasattr(self._controller, "set_af_relays"):
            raise HardwareError("AF ADwin backend is not connected.")
        payload = _adwin_event_payload(
            "set_af_relays", active_coil="off", one_chan_on=True
        )
        self._communication_logger.sent(payload, detail="AF safe field reset")
        try:
            if isinstance(self._controller, AdwinAFController):
                relay_word = self._reset_observed(self._controller.recover_safe_field, verify_dac=True)
            else:
                relay_word = self._reset_observed(lambda: self._controller.set_af_relays("off", one_chan_on=True))
            if not self._thermal.cooler_active and not self._thermal.cooler_run_owned:
                self._thermal.verify_cooler_off()
        except Exception as exc:
            self._status = f"AF safe field reset failed: {exc}"
            self._communication_logger.error(
                f"AF safe field reset failed: {exc}", payload=payload
            )
            raise
        self._communication_logger.received(
            _adwin_event_payload("set_af_relays_result", relay_word=int(relay_word), logical_mask=0, physical_word=int(relay_word)),
            detail="AF safe field reset confirmed",
        )
        self._status = "AF field reset confirmed."
        return self._status

    @pin_epoch
    def _reset_observed(self, reset, *, verify_dac=False):
        if feed_for(self) is None:
            return reset()
        with ExitStack() as stack:
            operations = tuple((field, stack.enter_context(scope(self, Channel[field.name], "af_reset", child=True)))
                               for field in (FieldKind.AF_AXIAL, FieldKind.AF_TRANSVERSE))
            for field, operation_id in operations:
                field_event(self, "reset_started", field, FieldPhase.RESET, operation_id, kind=ValueKind.REQUESTED)
            try:
                result = reset()
            except Exception as exc:
                for field, operation_id in operations:
                    field_event(self, "fault", field, FieldPhase.FAULT, operation_id, ok=False, detail=str(exc))
                raise
            for field, operation_id in operations:
                field_event(self, "off" if verify_dac else "relay_reset", field,
                            FieldPhase.OFF if verify_dac else FieldPhase.RESET, operation_id,
                            relays_off_verified=True, dac_zero_verified=True if verify_dac else None,
                            output_off_verified=True if verify_dac else None, ok=True if verify_dac else None)
            return result

    def status(self) -> str:
        try:
            self.require_relay_wiring(reload_if_idle=threading.current_thread() is self._wiring_owner)
        except HardwareError as exc:
            return f"{self._status} · {exc}"
        return f"{self._status} · Relay wiring confirmed"


class IrmArmBackendAdapter(_BaseBackend, IrmArmBackend):
    """Adapter-backed IRM/ARM backend using ADwin AF controller."""

    def __init__(
        self,
        cfg: IrmArmConfig | None = None,
        *,
        controller: object | None = None,
    ) -> None:
        super().__init__(simulated=False)
        self._cfg = cfg or IrmArmConfig()
        self._status = "IRM / ARM ADwin backend not connected"
        self._communication_logger = CommunicationLogger(
            "ADWIN_IRM_ARM", port="board:1", max_payload_chars=2048
        )
        self._controller = controller
        self._last_result = None
        self._connect()

    def _connect(self) -> None:
        if self._controller is None and AdwinAFController is None:
            raise HardwareUnavailableError("IRM / ARM ADwin classes are unavailable on this host.")
        try:
            if self._controller is None:
                board = AdwinBoardConfig.for_station()
                self._controller = AdwinAFController(board=board, limits=AdwinCoilLimits())
            version = _verify_adwin_controller(self._controller, label="IRM / ARM")
        except Exception as exc:
            self._controller = None
            self._status = f"IRM / ARM ADwin backend unavailable: {exc}"
            raise HardwareUnavailableError(self._status) from exc
        self._status = f"IRM / ARM ADwin backend connected (version probe {version})"

    def communication_events(self) -> tuple[CommunicationEvent, ...]:
        return tuple(self._communication_logger.transcript.events)

    def is_connected(self) -> bool:
        return self._controller is not None

    def status(self) -> str:
        if not self.is_connected():
            return self._status
        return "IRM / ARM ADwin backend connected"

    def apply_irm(self, *, max_field_mT: float, axis: str, ramp_label: str, steps: int) -> str:
        validate_irm_request(max_field_mT, axis or self._cfg.irm_axis, steps, self._cfg)
        raise HardwareError("Live IRM requires calibrated capacitor charge/readback/fire/discharge through the pulse treatment workflow.")

    def apply_arm(self, *, peak_af_mT: float, bias_mT: float, steps: int | None = None) -> str:
        validate_arm_request(peak_af_mT, bias_mT, self._cfg.irm_steps if steps is None else steps, self._cfg)
        raise HardwareError("Live ARM requires the queue's calibrated axial AF lifecycle and independent MCC bias circuit.")

    def reset_field(self) -> str:
        if self._controller is None or not hasattr(self._controller, "set_af_relays"):
            raise HardwareError("IRM / ARM ADwin backend is not connected.")
        payload = _adwin_event_payload(
            "set_af_relays", active_coil="off", one_chan_on=True
        )
        self._communication_logger.sent(payload, detail="IRM / ARM safe field reset")
        try:
            if isinstance(self._controller, AdwinAFController):
                relay_word = self._controller.recover_safe_field()
            else:
                relay_word = self._controller.set_af_relays("off", one_chan_on=True)
        except Exception as exc:
            self._status = f"IRM / ARM safe field reset failed: {exc}"
            self._communication_logger.error(
                f"IRM / ARM safe field reset failed: {exc}", payload=payload
            )
            raise
        self._communication_logger.received(
            _adwin_event_payload("set_af_relays_result", relay_word=int(relay_word), logical_mask=0, physical_word=int(relay_word)),
            detail="IRM / ARM safe field reset confirmed",
        )
        self._status = "IRM / ARM field reset confirmed."
        return self._status


class SquidNoCommBackend(_BaseBackend, SquidBackend):
    """No-comm SQUID backend."""

    def __init__(self, cfg: SquidConfig | None = None) -> None:
        super().__init__(simulated=True)
        self._cfg = cfg or SquidConfig()
        self._connected = False
        self._status = "No-comm SQUID simulation"
        self._squid_step_count = 0

    def is_connected(self) -> bool:
        return self._connected

    def status(self) -> str:
        return self._status

    def test_connection(self) -> bool:
        # Deterministic success path for simulation mode; avoids hardware lock-in.
        self._connected = True
        self._status = (
            f"Connected to SQUID serial simulator ({self._cfg.port}:{self._cfg.baud})"
        )
        return True

    def disconnect(self) -> None:
        self._connected = False
        self._status = "No-comm SQUID simulation disconnected"

    def read_squid(self) -> tuple[float, float, float]:
        self._squid_step_count += 1
        # Deterministic synthetic signal with decay + small phase drift.
        angle = self._squid_step_count * 0.55
        decay = 10 ** (-self._squid_step_count / 35.0)
        x = decay * 1.5e-6 * (1.0 + 0.04 * self._squid_step_count) * math.cos(angle)
        y = decay * 1.5e-6 * (1.0 + 0.04 * self._squid_step_count) * math.sin(angle)
        z = decay * 0.8e-6 * ((-1) ** self._squid_step_count)
        return (x, y, z)

    def read_susceptibility(self) -> float:
        x, y, z = self.read_squid()
        return float((x**2 + y**2 + z**2) ** 0.5)


class SusceptibilityNoCommBackend(_BaseBackend, SusceptibilityBackend):
    """Explicit deterministic bridge simulator for training and UI checks."""

    def __init__(self, cfg: SusceptibilityConfig | None = None) -> None:
        super().__init__(simulated=True)
        self._cfg = cfg or SusceptibilityConfig()
        self._zeroed = False
        self._count = 0
        self._status = "No-comm susceptibility bridge simulator"

    def is_connected(self) -> bool:
        return True

    def test_connection(self) -> bool:
        return True

    def disconnect(self) -> None:
        self._status = "No-comm susceptibility bridge simulator"

    def status(self) -> str:
        return self._status

    def zero(self) -> str:
        self._zeroed = True
        self._status = "Susceptibility bridge zeroed (simulated)"
        return "OK"

    def measure(self) -> float:
        if not self._zeroed:
            raise DiagnosticContractError(
                "Zero the simulated susceptibility bridge before measuring."
            )
        self._count += 1
        value = float(self._cfg.scale_factor) * (0.001 / self._count)
        self._status = f"Susceptibility measured: {value:.6g} (simulated)"
        return value

    def communication_events(self) -> tuple[CommunicationEvent, ...]:
        return ()


class SquidBackendAdapter(_BaseBackend, SquidBackend):
    """Adapter-backed SQUID backend using the shared updown_control SQUID client."""

    def __init__(self, cfg: SquidConfig | None = None) -> None:
        super().__init__(simulated=False)
        self._cfg = cfg or SquidConfig()
        self._reader = None
        self._baseline_raw: tuple[float, float, float] | None = None
        self._status = "SQUID transport not connected"

        calibration = _DEFAULT_SQUID_CALIBRATION.copy()
        if read_calibration_from_ini is not None and SquidCalibration is not None:
            try:
                self._calibration = SquidCalibration(**calibration)
            except TypeError:  # pragma: no cover - forward compatibility
                self._calibration = SquidCalibration()  # type: ignore[call-arg]
        else:  # pragma: no cover - optional dependency path
            self._calibration = _coerce_squid_calibration(calibration, _DEFAULT_SQUID_CALIBRATION)
        self._calibration = _ensure_squid_calibration(self._calibration)

    def is_connected(self) -> bool:
        return self._reader is not None and _to_bool_connected(self._reader.is_connected)

    @property
    def raw_client(self):
        """Underlying atomic 2G client, or ``None`` before connection.

        ``QueueHardwareBackend`` uses this to compose bracketed acquisition
        with the changer motion axes.
        """
        return getattr(self._reader, "raw_client", None)

    def prepare_raw_client(self):
        """Create the original reader without opening a port or reading hardware."""
        if SquidMomentReader is None:
            raise DiagnosticContractError(
                "SQUID transport is unavailable (updown_control dependencies missing)."
            )

        if self._reader is None:
            self._reader = SquidMomentReader()
        return self.raw_client

    def connect_for_acquisition(self) -> None:
        """Open the prepared client; bracketed acquisition owns resets and readings."""
        self.prepare_raw_client()
        reader = self._reader
        if _to_bool_connected(reader.is_connected):
            return
        try:
            reader.connect(self._cfg.port, baudrate=int(self._cfg.baud or 1200))
            if not _to_bool_connected(reader.is_connected):
                raise DiagnosticContractError('Original SQUID reader did not report an open connection.')
        except Exception as exc:
            self._status = f"SQUID connect failed ({self._cfg.port}:{self._cfg.baud}): {exc}"
            raise DiagnosticContractError(self._status) from exc

    def test_connection(self) -> bool:
        self._baseline_raw = None
        self.connect_for_acquisition()
        reader = self._reader

        try:
            self._baseline_raw = reader.take_baseline()
        except Exception as exc:
            self._status = f"SQUID connected but baseline read failed: {exc}"
            reader.disconnect()
            raise DiagnosticContractError(self._status) from exc

        self._reader = reader
        self._status = f"Connected to SQUID serial ({self._cfg.port}:{self._cfg.baud})"
        return True

    def disconnect(self) -> None:
        reader = self._reader
        if reader is not None:
            reader.disconnect()
            if _to_bool_connected(getattr(reader, 'is_connected', False)):
                raise DiagnosticContractError('Original SQUID reader remains connected after disconnect.')
        self._reader = None
        self._baseline_raw = None
        self._status = "SQUID transport disconnected"

    def set_demag_step(self, label: str) -> None:
        """Record a treatment label for compatibility with measurement worker calls."""
        # Full SQUID hardware control for AF/IRM treatment is intentionally
        # provided by dedicated AF/IRM pathways. Keep queue/measurement flows
        # from failing when treatment hooks are unavailable.
        self._status = f"SQUID demag step requested: {str(label)}"

    def status(self) -> str:
        return self._status

    def _ensure_connected(self) -> None:
        if self._reader is None or not _to_bool_connected(self._reader.is_connected):
            raise DiagnosticContractError("SQUID transport is not connected.")

    def read_squid(self) -> tuple[float, float, float]:
        self._ensure_connected()
        if self._baseline_raw is None:
            raise DiagnosticContractError("SQUID baseline has not been established.")
        calibration = _ensure_squid_calibration(self._calibration)
        x_emu, y_emu, z_emu, _moment_emu = self._reader.read_moment(  # type: ignore[union-attr]
            calibration,
            self._baseline_raw,
        )
        moment = (float(x_emu), float(y_emu), float(z_emu))
        emit(self, "diagnostic_xyz", lambda stamp: SquidReading(stamp, role="diagnostic", moment_emu=moment))
        return moment

    @pin_epoch
    def read_raw_xyz(self) -> tuple[float, float, float]:
        self._ensure_connected()
        raw = self.raw_client.read_xyz_raw()
        emit(self, "diagnostic_raw", lambda stamp: SquidReading(stamp, role="diagnostic raw", raw_xyz=tuple(raw)))
        return raw

    def run_legacy_diagnostic(self, action, *, owns_device, axis="X", rate="1"):
        """Execute a named VB6 action under the caller's SQUID lease."""
        from rapidpy_common.hardware_safety import HardwareSafetyStore, default_safety_path

        if action not in {"initialize", "count", "dvm", "range", "set_rate"}:
            raise DiagnosticContractError(f"Unknown SQUID action: {action!r}.")
        if owns_device() is not True:
            raise DiagnosticContractError("The SQUID diagnostic requires exclusive device ownership.")
        axis = str(axis).strip().upper()
        if action != "initialize" and axis not in {"X", "Y", "Z"}:
            raise DiagnosticContractError("Select one SQUID axis for this diagnostic.")
        if action == "set_rate" and rate not in {"1", "F", "T", "H", "E"}:
            raise DiagnosticContractError("Select a legacy SQUID rate.")
        store = HardwareSafetyStore(default_safety_path())
        with store.operation_lease():
            if store.pending() is not None or owns_device() is not True:
                raise DiagnosticContractError("Recover the original station operation before running SQUID diagnostics.")
            self.connect_for_acquisition()
            if action == "initialize":
                self._baseline_raw = None
                return self.raw_client.initialize_legacy()
            if action == "set_rate":
                self._baseline_raw = None
                return self.raw_client.set_range(axis, rate)
            return self.raw_client.read_legacy_diagnostic(axis, action)

    def read_susceptibility(self) -> float:
        raise DiagnosticContractError(
            "The SQUID adapter measures magnetic moment, not susceptibility. "
            "Use a configured Bartington susceptibility bridge adapter."
        )


class SusceptibilityBackendAdapter(_BaseBackend, SusceptibilityBackend):
    """Live diagnostic adapter for the Bartington bridge serial protocol."""

    def __init__(
        self,
        cfg: SusceptibilityConfig | None = None,
        *,
        client: SusceptibilitySerialClient | None = None,
    ) -> None:
        super().__init__(simulated=False)
        self._cfg = cfg or SusceptibilityConfig()
        if not self._cfg.enabled:
            raise HardwareUnavailableError(
                "Susceptibility bridge is disabled in application settings."
            )
        transport_cfg = SusceptibilityTransportConfig(
            port=str(self._cfg.port),
            baud=int(self._cfg.baud),
            parity=str(self._cfg.parity),
            bytesize=int(self._cfg.bytesize),
            stopbits=float(self._cfg.stopbits),
            response_timeout_s=float(self._cfg.response_timeout),
            scale_factor=float(self._cfg.scale_factor),
        )
        self._client = client or SusceptibilitySerialClient(transport_cfg)
        self._status = (
            f"Susceptibility bridge ready ({self._cfg.port}:{self._cfg.baud}); disconnected"
        )

    def is_connected(self) -> bool:
        return bool(self._client.is_connected)

    def status(self) -> str:
        return self._status

    def test_connection(self) -> bool:
        """Open the bridge only after an operator-owned workflow requests it."""

        if not self._client.is_connected:
            self._client.connect()
        if not self._client.is_connected:
            raise HardwareUnavailableError(
                f"Susceptibility bridge did not connect on {self._cfg.port}:{self._cfg.baud}."
            )
        self._status = (
            f"Connected to susceptibility bridge ({self._cfg.port}:{self._cfg.baud})"
        )
        return True

    def _require_connected(self) -> None:
        if not self.is_connected():
            raise DiagnosticContractError(
                "Susceptibility bridge is disconnected. Connect it before sending commands."
            )

    def zero(self) -> str:
        self._require_connected()
        reply = self._client.zero()
        self._status = "Susceptibility bridge zero confirmed."
        emit(self, "bridge_zero", lambda stamp: SusceptibilityReading(stamp, phase="bridge_zero", ok=True, detail=reply))
        return reply

    def measure(self) -> float:
        self._require_connected()
        value = self._client.measure()
        self._status = f"Susceptibility bridge reading: {value:.9g}"
        emit(self, "bridge_measure", lambda stamp: SusceptibilityReading(
            stamp, phase="bridge_measure", scaled_raw=value, reported_units="bridge scaled", ok=True,
        ))
        return value

    def disconnect(self) -> None:
        self._client.close()
        self._status = "Susceptibility bridge disconnected."

    def communication_events(self) -> tuple[CommunicationEvent, ...]:
        return self._client.communication_events()


@runtime_checkable
class DCMotorBackend(Protocol):
    """Adapter contract for DC motor diagnostic operations."""

    def connect(self, port: str, baudrate: int) -> None:
        ...

    def disconnect(self) -> None:
        ...

    def is_connected(self) -> bool:
        ...

    def move_motor(self, axis: str, *, target: int, speed: int, wait_for_stop: bool = True) -> tuple[int, int, bool]:
        ...

    def spin_turning(self, *, speed_rps: float, duration_s: float = 60.0) -> tuple[int, int, bool]:
        ...

    def goto_hole(self, *, hole: float) -> float:
        ...

    def read_xy_position(self) -> tuple[int, int]:
        ...

    def read_alignment_position(self) -> tuple[int, int, int]:
        ...

    def view_depth_limit(self) -> int:
        ...

    def lower_tube_to_view(self, depth_counts: int) -> int:
        ...

    def move_xy_to(self, x: int, y: int, *, tube_down: bool = False) -> tuple[int, int]:
        ...

    def jog_xy(self, dx: int, dy: int, *, speed: int | None = None, tube_down: bool = False) -> tuple[int, int]:
        ...

    def reload_xy_positions(self, geometry) -> None:
        ...

    def read_hole(self, axis: str) -> float:
        ...

    def home_to_top(self) -> None:
        ...

    def home_xy_to_center(self, *, empty_rod_confirmed: bool = False) -> tuple[int, int]:
        ...

    def move_xy_to_corner(self) -> tuple[int, int]:
        ...

    def sample_pickup(self) -> tuple[int, int, bool]:
        ...

    def sample_dropoff(self, use_xy_table: bool = True) -> tuple[int, int, bool]:
        ...

    def available_axes(self) -> tuple[str, ...]:
        """Return the axis labels supported by this backend."""
        ...

    def read_telemetry(self, axis: str) -> MotorTelemetry:
        ...

    def status(self) -> str:
        ...


XY_JOG_MAX = 5000  # VB6 MoveCounts


ARRIVED = 60  # counts (0.6 mm): a lift this close to the view height has arrived



def check_tube_above_tray(lift, tray_bottom, counts_per_cm):
    """Alignment moves X and Y with the tube down only while it is above the tray bottom."""
    if tray_bottom >= 0:
        raise HardwareError('Set the tray bottom (SampleBottom) before moving the tray with the tube down.')
    if lift > 0 or lift <= tray_bottom:
        mm = -10 * lift / counts_per_cm if counts_per_cm else 0
        bottom = -10 * tray_bottom / counts_per_cm if counts_per_cm else 0
        raise HardwareError(f'The tube is {mm:.1f} mm below the top, at or below the tray bottom '
                            f'({bottom:.1f} mm). Raise it before moving X and Y.')


def _check_view_depth(depth, limit):
    if type(depth) is not int or not limit <= depth <= 0:
        raise HardwareError('Choose a view height between the top and the viewing limit.')


def check_xy_target(geometry, controller, x, y):
    """Bound alignment to the saved tray and home, allowing one landing tolerance at the edges."""
    if not geometry.use_xy_table or not geometry.xy_positions:
        raise HardwareError('Load the XY tray positions first.')
    margin = int(geometry.xy_reach())
    for index, (name, value) in enumerate(zip('XY', (x, y))):
        counts = [p[index + 1] for p in geometry.xy_positions] + [geometry.xy_home[index]]
        low = max(min(counts) - margin, controller.xy_neg_homing_distance, -2**31)
        high = min(max(counts) + margin, controller.xy_pos_homing_distance, 2**31 - 1)
        if type(value) is not int or not low <= value <= high:
            raise HardwareError(f'{name} must be a whole number from {low} to {high} counts.')


@dataclass
class _DCMotorSimulationState:
    port: str = ""
    baud: int = 9600
    connected: bool = False
    x_pos: float = 0.0
    y_pos: float = 0.0
    updown_pos: float = 0.0
    turning_pos: float = 0.0
    sample_loaded: bool = False
    last_status: str = "No-comm simulation"
    target_positions: dict[str, int] | None = None


class DCMotorNoCommBackend(_BaseBackend, DCMotorBackend):
    """Deterministic no-comm simulator used by diagnostics."""

    def __init__(self, *, port: str = "COM3", baud: int = 9600) -> None:
        super().__init__(simulated=True)
        self._state = _DCMotorSimulationState(port=port, baud=int(baud))
        self._slot_geometry = None
        self._controller = MotorControllerConfig()
        self._lift_counts_per_cm = 961
        self._state.target_positions = {
            "Changer (X)": 0,
            "Turning": 0,
            "Up/Down": 0,
            "Changer (Y)": 0,
        }
        self._axes = {
            "Changer (X)",
            "Turning",
            "Up/Down",
            "Changer (Y)",
        }
        self._rng = random.Random(0xB15)

    def connect(self, port: str, baudrate: int) -> None:
        self._state.port = str(port)
        self._state.baud = int(baudrate)
        self._state.connected = True
        self._state.last_status = f"Connected (sim) to {self._state.port}@{self._state.baud}"

    def disconnect(self) -> None:
        self._state.connected = False
        self._state.last_status = "Disconnected (sim)"

    def is_connected(self) -> bool:
        return bool(self._state.connected)

    def _require_axis(self, axis: str) -> None:
        if axis not in self._axes:
            raise ValueError(f"Unknown axis '{axis}'.")

    def status(self) -> str:
        return self._state.last_status

    def move_motor(self, axis: str, *, target: int, speed: int, wait_for_stop: bool = True) -> tuple[int, int, bool]:
        del wait_for_stop
        self._require_axis(axis)
        if axis in ('Changer (X)', 'Changer (Y)'):
            self._require_lift_clearance()
        return self._simulate_move(axis, target, speed)

    def _simulate_move(self, axis, target, speed):
        jitter = self._rng.uniform(-0.2, 0.2) if speed > 0 else 0.0
        final = int(float(target) + jitter)
        self._state.target_positions[axis] = int(target)
        if axis == "Changer (X)":
            self._state.x_pos = float(target)
        elif axis == "Turning":
            self._state.turning_pos = float(target)
        elif axis == "Up/Down":
            self._state.updown_pos = float(target)
        else:
            self._state.y_pos = float(target)
        with scope(self, Channel[self._twin_axis(axis).name], "simulation_move", child=True) as operation_id:
            emit(self, "request", lambda stamp: MoveIntent(
                stamp, self._twin_axis(axis), operation_id, target_raw=target, command_raw=target,
                move_mode=MoveMode.ABSOLUTE, velocity_native=speed,
            ), kind=ValueKind.REQUESTED, operation_id=operation_id)
            emit(self, "stopped", lambda stamp: AxisSample(
                stamp, self._twin_axis(axis), final, MotionPhase.STOPPED, operation_id=operation_id,
            ), operation_id=operation_id)
        return (target, final, True)

    @staticmethod
    def _twin_axis(axis):
        return {"Changer (X)": Axis.X, "Changer (Y)": Axis.Y, "Turning": Axis.TURN, "Up/Down": Axis.LIFT}[axis]

    def spin_turning(self, *, speed_rps: float, duration_s: float = 60.0) -> tuple[int, int, bool]:
        if speed_rps == 0:
            return (int(self._state.turning_pos), int(self._state.turning_pos), True)
        self._state.turning_pos -= speed_rps * 360.0 * float(duration_s)
        final = int(self._state.turning_pos)
        return (int(self._state.turning_pos), final, True)

    def goto_hole(self, *, hole: float) -> float:
        self._require_lift_clearance()
        if self._slot_geometry is not None:
            self.move_xy_to(*self._slot_geometry.xy_target(hole))
            return float(hole)
        try:
            hole_value = float(hole)
        except (TypeError, ValueError) as exc:
            raise ValueError("Hole must be numeric.") from exc
        self._state.x_pos = hole_value * 1000.0
        self._state.target_positions["Changer (X)"] = int(self._state.x_pos)
        return self._state.x_pos / 1000.0

    def read_hole(self, axis: str) -> float:
        self._require_axis(axis)
        if axis != "Changer (X)":
            raise ValueError(f"Reading hole is only supported on Changer (X), got '{axis}'.")
        if self._slot_geometry is not None:
            return float(self._slot_geometry.slot_from_xy_counts(*self.read_xy_position()))
        return convert_position_to_hole(
            int(self._state.x_pos),
            slot_min=1,
            slot_max=101,
            one_step=-1000,
        )

    def home_to_top(self) -> None:
        self._state.updown_pos = 0.0
        self._state.target_positions['Up/Down'] = 0
        self._state.last_status = "Homed to top (sim)"

    def connect_for_survey(self):
        self.connect(self._state.port, self._state.baud)

    def finish_tray_survey(self):
        self.disconnect()

    def reload_xy_positions(self, geometry, controller=None, lift_counts_per_cm=None):
        self._slot_geometry = geometry
        if controller is not None:
            self._controller = controller
            self._lift_counts_per_cm = abs(lift_counts_per_cm or 961)

    def _require_lift_clearance(self):
        if self._state.updown_pos != 0:
            raise HardwareError('Use Raise to top before moving the tray.')

    def read_alignment_position(self):
        return int(self._state.x_pos), int(self._state.y_pos), int(self._state.updown_pos)

    def read_xy_position(self):
        self._require_lift_clearance()
        return self.read_alignment_position()[:2]

    def view_depth_limit(self):
        from .tray_survey import SurveySettings
        bottom = self._controller.sample_bottom
        return (bottom if bottom < 0 else -5000) + SurveySettings().start_above

    def lower_tube_to_view(self, depth_counts):
        _check_view_depth(depth_counts, self.view_depth_limit())
        if self._slot_geometry is None:
            raise HardwareError('Load the XY tray positions first.')
        x, y, z = self.read_alignment_position()
        try:
            cup = self._slot_geometry.slot_from_xy_counts(x, y)
        except ValueError as exc:
            raise HardwareError('The tray is between cups. Move to a cup first.') from exc
        if self._slot_geometry.is_empty(cup):
            raise HardwareError(f'The tube cannot come down over hole {cup}.')
        if depth_counts == 0 and z:
            raise HardwareError('Use Raise to top to bring the tube up.')
        self._state.updown_pos = self._state.target_positions['Up/Down'] = depth_counts
        x, y, z = self.read_alignment_position()
        if self._slot_geometry.slot_from_xy_counts(x, y) != cup:
            raise HardwareError(f'The tray moved away from cup {cup}. Raise the tube and check the tray.')
        return z

    def move_xy_to(self, x, y, *, speed=None, tube_down=False):
        if tube_down:
            check_tube_above_tray(self._state.updown_pos, self._controller.sample_bottom, self._lift_counts_per_cm)
        else:
            self.read_xy_position()
        if self._slot_geometry is not None:
            check_xy_target(self._slot_geometry, self._controller, x, y)
        speed = min(speed or self._controller.changer_speed, self._controller.changer_speed)
        for axis, target in (('Changer (X)', x), ('Changer (Y)', y)):
            self._require_axis(axis)
            self._simulate_move(axis, target, speed)  # the lift was checked above
        return self.read_alignment_position()[:2] if tube_down else self.read_xy_position()

    def jog_xy(self, dx, dy, *, speed=None, tube_down=False):
        if any(type(v) is not int or abs(v) > XY_JOG_MAX for v in (dx, dy)):
            raise HardwareError(f'Jog by at most {XY_JOG_MAX} counts.')
        x, y = self.read_alignment_position()[:2] if tube_down else self.read_xy_position()
        return self.move_xy_to(x + dx, y + dy, speed=speed, tube_down=tube_down)

    def home_xy_to_center(self, *, empty_rod_confirmed=False) -> tuple[int, int]:
        self._require_lift_clearance()
        if self._slot_geometry is not None:
            return self.move_xy_to(*self._slot_geometry.xy_home)
        self._state.x_pos = 0.0
        self._state.y_pos = 0.0
        return (int(self._state.x_pos), int(self._state.y_pos))

    def move_xy_to_corner(self) -> tuple[int, int]:
        self._require_lift_clearance()
        self._state.x_pos = -3000.0
        self._state.y_pos = -2500.0
        return (int(self._state.x_pos), int(self._state.y_pos))

    def sample_pickup(self) -> tuple[int, int, bool]:
        self._state.sample_loaded = True
        return (1, 1, True)

    def sample_dropoff(self, use_xy_table: bool = True) -> tuple[int, int, bool]:
        del use_xy_table
        self._state.sample_loaded = False
        return (1, 1, True)

    def available_axes(self) -> tuple[str, ...]:
        return tuple(self._axes)

    def read_telemetry(self, axis: str) -> MotorTelemetry:
        self._require_axis(axis)
        if not self._state.connected:
            raise HardwareError("Motor controller is not connected (simulated).")
        if axis == "Changer (X)":
            actual = int(self._state.x_pos)
        elif axis == "Turning":
            actual = int(self._state.turning_pos)
        elif axis == "Up/Down":
            actual = int(self._state.updown_pos)
        else:
            actual = int(self._state.y_pos)

        target = int(self._state.target_positions.get(axis, actual))
        return MotorTelemetry(
            timestamp=time.monotonic(),
            axis_name=axis,
            target_position=target,
            actual_position=actual,
            position_error=int(self._rng.uniform(-6.0, 6.0)),
            velocity_1=int(self._rng.uniform(-120, 120)),
            velocity_2=int(self._rng.uniform(-160, 160)),
            actual_torque=int(self._rng.uniform(-280, 280)),
        )


def _guard_dc_motor_motion(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        names = {'spin_turning': ('Turning',), 'home_to_top': ('Up/Down',)}
        return self._run_motion(method.__name__, names[method.__name__],
            {'args': list(args), 'kwargs': kwargs}, lambda _observations: method(self, *args, **kwargs))
    return guarded


class DCMotorBackendAdapter(_BaseBackend, DCMotorBackend):
    """Hardware adapter used by the DC Motor diagnostic dialog."""

    def __init__(
        self,
        *,
        port: str,
        baud: int,
        config=None,
    ) -> None:
        super().__init__(simulated=False)
        self._communication_logger = CommunicationLogger(
            "DC_MOTOR", port=str(port), max_payload_chars=2048
        )
        self._client = MotorSerialClient(trace=self._trace)
        if config is not None and not config.motor_station.calibration_source:
            raise HardwareUnavailableError('Import and accept the original motor station wiring before live integrated DC motor diagnostics.')
        self._axes = {
            "Changer (X)": MotorAxisConfig("ChangerX", 1, 1),
            "Turning": MotorAxisConfig("Turning", 2, 2),
            "Up/Down": MotorAxisConfig("UpDown", 3, 3),
            "Changer (Y)": MotorAxisConfig("ChangerY", 4, 4),
        }
        self.wiring_summary = ""
        self._station_baud = None
        self.use_xy_table = None
        self._lift_counts_per_cm = abs(config.motor_station.lift_counts_per_cm or 0) if config is not None else 0
        self._sample_top = int(config.motion.sample_top or 0) if config is not None else 0
        self._slot_geometry = None
        self._slot_error = ''
        self._reference_connection_id = None
        if config is not None and config.motor_station.calibration_source:
            from .hardware_contracts import _build_motor_controller_config
            from .queue_station import QueueStationGeometry
            from rapidpy_common.motor_routing import RoutedMotorSerialClient
            station = config.motor_station
            if type(station.baud) is not int or station.baud <= 0:
                raise HardwareUnavailableError('Restore the accepted motor station baud rate.')
            self.use_xy_table = station.use_xy_table
            axis_keys = station.motor_axis_keys()
            bindings = {}
            for label, key in (("Changer (X)", "changer_x"), ("Turning", "turning"), ("Up/Down", "updown"), ("Changer (Y)", "changer_y")):
                if key not in axis_keys:
                    self._axes.pop(label)
                    continue
                axis = self._axes[label]
                axis.port = station.ports.get(key, "")
                axis.address = station.addresses.get(key, 0)
                bindings[key] = axis
            if not station.routing_matches(bindings):
                raise HardwareUnavailableError('Restore the accepted DC motor station wiring.')
            self._client = RoutedMotorSerialClient(_build_motor_controller_config(config), list(self._axes.values()), trace=self._trace)
            self._station_baud = station.baud
            self.wiring_summary = "; ".join(f"{label}: {axis.port} @{axis.address}" for label, axis in self._axes.items())
            try:
                geometry = QueueStationGeometry.from_config(config, use_xy_table=self.use_xy_table)
                if not geometry.use_xy_table and (abs(self._client.config.sample_hole_alignment_offset) >= .5
                        or abs(geometry.one_step) * geometry.slot_max >= 2**31):
                    raise ValueError('Chain alignment or full-loop travel exceeds the calibrated count envelope.')
                self._slot_geometry = geometry
            except ValueError as exc:
                self._slot_error = str(exc)
        self._port = ""
        self._baud = 9600
        self._connected = False
        self._status = "Disconnected (manual)"
        from rapidpy_common.hardware_safety import HardwareSafetyStore, default_safety_path
        self._safety_store = HardwareSafetyStore(default_safety_path())
        self._state_lock = threading.RLock()
        self._operation_active = False
        self._stop_event = threading.Event()
        self._cancel_check = None
        self._background_thread = None
        self._last_operation_result = None
        if port:
            self._port = str(port)
            self._baud = int(baud)

    @property
    def operation_active(self):
        return self._operation_active

    @property
    def slot_range(self):
        geometry = self._slot_geometry
        return (geometry.slot_min, geometry.slot_max) if geometry is not None else None

    @property
    def can_address_slots(self):
        return self._station_baud is None or (
            self._slot_geometry is not None and self._reference_connection_id is not None
            and self._reference_connection_id == self._client._connection_id)

    @property
    def can_recover_pending(self):
        pending = self._safety_store.pending()
        return bool(pending and pending['family'] == 'motion_diagnostic' and
                    pending['profile'].get('helper') == 'rapid_main_dc_motors')

    @property
    def can_control_stopped_queue(self):
        """A stopped run is waiting for its shutdown, and it used these same motors."""
        pending = self._safety_store.pending()
        if not pending or pending['family'] != 'queue' or pending['profile'].get('helper') != 'rapid_main_queue':
            return False
        saved = pending['profile'].get('stage_profiles', {}).get('motion', {}).get('axes', {})
        wiring = lambda axes: {(axis['motor_id'], axis['address'], axis['port'].upper()) for axis in axes}
        return bool(saved) and wiring(saved.values()) == wiring(map(asdict, self._axes.values()))

    def _run_beside_stopped_queue(self, call=None):
        """Stop every motor, then make one allowed move. The queue's own record stays pending throughout."""
        self._require_connected()
        with self._state_lock:
            if self._operation_active:
                raise HardwareError('Another DC motor operation still owns the station.')
            self._stop_event.clear()
            self._operation_active = True
        self._client._motion_cancel_check = lambda: self._stop_event.is_set() or (
            self._cancel_check is not None and self._cancel_check())
        observations = []
        try:
            with self._safety_store.operation_lease():
                if not self.can_control_stopped_queue:
                    raise HardwareError('The stopped run changed. Reopen DC Motors to check it.')
                self._observe_stopped(self._axes, observations, 'before')
                if call is not None:
                    try:
                        call(observations)
                    finally:
                        self._observe_stopped(self._axes, observations, 'after')
            return {name: samples[-1]['position_raw'] for name, samples in observations[-1]['axes'].items()}
        finally:
            with self._state_lock:
                self._client._motion_cancel_check = None
                self._operation_active = False

    def set_cancel_check(self, check):
        self._cancel_check = check

    def request_stop(self):
        self._stop_event.set()

    def _safety_profile(self, port=None, baud=None):
        return {'helper': 'rapid_main_dc_motors', 'port': str(self._port if port is None else port).upper(),
                'baud': self._baud if baud is None else baud,
                'axes': {name: asdict(axis) for name, axis in self._axes.items()},
                'native_config': asdict(getattr(self._client, 'config', MotorControllerConfig()))}

    @pin_epoch
    def _run_motion(self, action, names, parameters, call, *, asynchronous=False, timeout_s=360):
        from rapidpy_common.motor_diagnostic_safety import motor_axes_diagnostic_operation
        self._require_connected()
        if self.can_control_stopped_queue:
            if action != 'home_to_top':
                raise HardwareError('Shut down the stopped run before moving this motor. '
                                    'Only Stop All Motors and Home Z to Top work until then.')
            return self._run_beside_stopped_queue(call)
        if any(name not in self._axes for name in names):
            raise ValueError('Unknown DC motor axis.')
        axes = [self._axes[name] for name in names]
        with self._state_lock:
            if self._operation_active:
                raise HardwareError('Another DC motor operation still owns the station.')
            self._stop_event.clear()
            if self._cancel_check is not None and self._cancel_check():
                raise HardwareError('DC motor command cancelled before initialization.')
            self._operation_active = True
            self._background_thread = None
        deadline = time.monotonic() + timeout_s
        self._client._motion_cancel_check = lambda: self._stop_event.is_set() or time.monotonic() >= deadline or (self._cancel_check is not None and self._cancel_check())
        manager = motor_axes_diagnostic_operation(self._client, axes,
            {'action': action, 'axes': list(names), 'parameters': parameters, 'owner_app': 'rapid_main'},
            self._safety_profile(), store=self._safety_store)
        entered = False
        transferred = False
        try:
            observations = manager.__enter__()
            entered = True
            result = call(observations)
            observations.append({'result': result})
            if self._client._motion_cancel_check():
                raise HardwareError('DC motor command stopped or its operation deadline expired.')
            if asynchronous:
                def settle():
                    failure = None
                    try:
                        self._client.wait_for_motor_stop(axes[0])
                        if self._client._motion_cancel_check():
                            raise HardwareError('Asynchronous motor move stopped or its operation deadline expired.')
                        position = self._client.read_position(axes[0])
                        if abs(position - result[0]) > 150:
                            raise HardwareError('Asynchronous motor move stopped short of its requested target.')
                        observations.append({'settled_result': (result[0], position, True)})
                    except BaseException as exc:
                        failure = exc
                    try:
                        manager.__exit__(type(failure) if failure else None, failure, failure.__traceback__ if failure else None)
                    except BaseException as cleanup:
                        failure = cleanup
                    finally:
                        with self._state_lock:
                            self._last_operation_result = (result[0], position, True) if failure is None else None
                            self._status = 'Asynchronous move finished after verified cleanup.' if failure is None else 'Asynchronous move failed: ' + str(failure)
                            self._client._motion_cancel_check = None
                            self._operation_active = False
                    if failure is not None:
                        self._communication_logger.error(self._status)
                self._background_thread = threading.Thread(target=settle, name='rapid-dc-motor-settle', daemon=True)
                self._background_thread.start()
                transferred = True
                entered = False  # The settling thread owns terminal cleanup.
                return result
            entered = False
            manager.__exit__(None, None, None)
            self._last_operation_result = result
            return result
        except BaseException as exc:
            if entered:
                entered = False
                manager.__exit__(type(exc), exc, exc.__traceback__)
            raise
        finally:
            if not transferred:
                with self._state_lock:
                    self._client._motion_cancel_check = None
                    self._operation_active = False

    def recover_stop(self, *, expected=None):
        from rapidpy_common.hardware_safety import HardwareSafetyError
        from rapidpy_common.motor_diagnostic_safety import finish_motor_axes
        from rapidpy_common.startup_closeout import owner_of
        from .safety_recovery import pending_recovery_message
        self._require_connected()
        if expected is None and self.can_control_stopped_queue:
            return self._run_beside_stopped_queue()
        with self._state_lock:
            if self._operation_active:
                raise HardwareSafetyError('Stop and wait for the active DC motor command before recovery.')
            with self._safety_store.operation_lease():
                profile = self._safety_profile()
                pending = self._safety_store.pending()
                if expected is not None and (pending is None or pending['token'] != expected['token']):
                    raise HardwareSafetyError('The unfinished operation changed. Open DC Motors to check it.')
                if pending is not None:
                    if pending['family'] != 'motion_diagnostic' or owner_of(pending).app_id != 'rapid_main':
                        raise HardwareSafetyError(pending_recovery_message(state=pending))
                    pending = self._safety_store.pending(profile)
                    names = pending['plan'].get('axes', [])
                    if not names or any(name not in self._axes for name in names):
                        raise HardwareSafetyError('The persisted DC motor axis plan is invalid.')
                else:
                    names = list(self._axes)
                    self._safety_store.begin('motion_diagnostic',
                        {'action': 'verify_dc_motors_stopped', 'axes': names, 'owner_app': 'rapid_main'}, profile)
                    pending = self._safety_store.pending(profile)
                return finish_motor_axes(self._client, [self._axes[name] for name in names], self._safety_store,
                    pending['token'], profile, pending['plan'], [], recovery=True)

    def _trace(self, direction: str, payload: str, detail: str) -> None:
        if detail.startswith("port="):
            self._communication_logger.port = detail.partition(" ")[0].removeprefix("port=")
        if direction == "TX":
            self._communication_logger.sent(payload, detail=detail)
        elif direction == "RX":
            self._communication_logger.received(payload, detail=detail)
        elif direction == "ERROR":
            self._communication_logger.error(detail, payload=payload)
        else:
            self._communication_logger.info(detail or payload)

    def communication_events(self) -> tuple[CommunicationEvent, ...]:
        return tuple(self._communication_logger.transcript.events)

    def _require_move_success(self, action: str, result: object) -> None:
        if getattr(result, "success", False) is True:
            return
        detail = (
            f"{action} failed: target={getattr(result, 'target', 'unknown')} "
            f"final={getattr(result, 'final_position', 'unknown')}"
        )
        self._communication_logger.error(detail)
        raise HardwareError(detail)

    def _require_target(self, result):
        if abs(result.final_position - result.target) > 150:
            raise HardwareError(f'Motor stopped short of its target: target={result.target} final={result.final_position}')

    def connect(self, port: str, baudrate: int) -> None:
        if self.operation_active:
            raise HardwareError('Wait for DC motor cleanup before changing connections.')
        self._reference_connection_id = None
        self._port = str(port)
        self._baud = int(baudrate)
        if self._station_baud is not None:
            self._baud = self._station_baud
        self._communication_logger.port = self._port
        try:
            with self._safety_store.operation_lease():
                pending = self._safety_store.pending()
                if pending is not None and not self.can_control_stopped_queue:
                    from rapidpy_common.startup_closeout import owner_of
                    from .safety_recovery import pending_recovery_message
                    if pending['family'] != 'motion_diagnostic' or owner_of(pending).app_id != 'rapid_main':
                        raise HardwareError(pending_recovery_message(state=pending))
                    self._safety_store.pending(self._safety_profile())
                self._client.connect(self._port, baudrate=self._baud)
        except Exception as exc:  # pragma: no cover - hardware transport behavior
            raise HardwareError(f"Unable to connect motor controller at {self._port}:{self._baud}: {exc}") from exc
        self._connected = True

    def disconnect(self) -> None:
        if self.operation_active:
            raise HardwareError('Wait for verified DC motor cleanup before disconnecting.')
        self._reference_connection_id = None
        try:
            self._client.disconnect()
        finally:
            self._connected = False

    def is_connected(self) -> bool:
        return bool(self._connected and _to_bool_connected(self._client.is_connected))

    def available_axes(self) -> tuple[str, ...]:
        return tuple(self._axes.keys())

    def _require_connected(self) -> None:
        if not self.is_connected():
            raise HardwareError("Motor controller is not connected.")

    def move_motor(self, axis: str, *, target: int, speed: int, wait_for_stop: bool = True) -> tuple[int, int, bool]:
        axis_cfg = self._axes.get(axis)
        if axis_cfg is None:
            raise ValueError(f"Unknown axis '{axis}'.")
        lateral = self._station_baud is not None and axis in ('Changer (X)', 'Changer (Y)')
        names = (axis, 'Up/Down') if lateral else (axis,)

        def move(observations):
            if lateral:
                self._require_lift_clearance(self._observe_stopped(names, observations, 'before_move'))
            result = self._client.move_motor(axis_cfg, target, int(speed), wait_for_stop=bool(wait_for_stop))
            self._require_move_success(f"move {axis}", result)
            if wait_for_stop:
                try:
                    self._require_target(result)
                except Exception:
                    if getattr(self._client, "_twin_observer", None) is not None:
                        self._client._observe_twin("proof", axis_cfg, result.final_position, False, "target verification")
                    raise
            return result.target, result.final_position, result.success

        return self._run_motion('move_motor', names,
            {'args': [axis], 'kwargs': dict(target=target, speed=speed, wait_for_stop=wait_for_stop)},
            move, asynchronous=wait_for_stop is False)

    @_guard_dc_motor_motion
    def spin_turning(self, *, speed_rps: float, duration_s: float = 60.0) -> tuple[int, int, bool]:
        self._require_connected()
        result = self._client.turning_motor_spin(
            self._axes["Turning"],
            speed_rps=float(speed_rps),
            duration_s=float(duration_s),
        )
        self._require_move_success("spin Turning", result)
        self._client.wait_for_motor_stop(self._axes['Turning'], timeout_s=float(duration_s) + 15.)
        position = self._client.read_position(self._axes['Turning'])
        if abs(position - result.target) > 150:
            raise HardwareError('Turning spin stopped short of the requested target.')
        return (result.target, position, True)

    def _require_slot_geometry(self):
        if self._slot_geometry is None:
            raise HardwareError(self._slot_error or 'Import the original changer geometry before using calibrated slots.')
        return self._slot_geometry

    def _require_slot_reference(self):
        self._require_slot_geometry()
        if not self.can_address_slots:
            raise HardwareError('Establish the changer reference on this connection before using calibrated slots.')

    def _changer_labels(self):
        return ('Changer (X)', 'Changer (Y)') if self.use_xy_table else ('Changer (X)',)

    def set_twin_feed(self, feed):
        super().set_twin_feed(feed)
        hook = getattr(self._client, "set_twin_observer", None)
        if hook is not None:
            hook(MotorFeedObserver(feed, chain=not self.use_xy_table) if feed is not None else None)

    def _observe_stopped(self, names, observations, phase):
        from rapidpy_common.motor_diagnostic_safety import verify_stopped_in_place
        stopped, errors = {}, []
        for name in names:
            samples, failure = verify_stopped_in_place(self._client, self._axes[name])
            stopped[name] = samples
            if failure:
                errors.append(f'{name}: {failure}')
            observer = getattr(self._client, "_twin_observer", None)
            if observer is not None and samples:
                self._client._observe_twin("proof", self._axes[name], samples[-1]["position_raw"], not failure, phase)
        observations.append(dict(phase=phase, axes=stopped))
        if errors:
            raise HardwareError('Stationary readbacks are unverified: ' + '; '.join(errors))
        return {name: samples[-1]['position_raw'] for name, samples in stopped.items()}

    def _require_lift_clearance(self, positions):
        bottom = self._client.config.sample_bottom
        if (bottom >= 0 or abs(positions['Up/Down']) > abs(bottom) * .1
                or self._client.check_internal_status(self._axes['Up/Down'], 4) != 1):
            raise HardwareError('Verify lift clearance and the live top switch before moving the changer.')

    def _slot_from_readbacks(self, readbacks, *, observed=True):
        geometry = self._require_slot_geometry()
        if geometry.use_xy_table:
            slot = geometry.slot_from_xy_counts(readbacks['Changer (X)'], readbacks['Changer (Y)'])
        else:
            slot = geometry.slot_from_counts(readbacks['Changer (X)'],
                alignment_offset=self._client.config.sample_hole_alignment_offset)
        if observed:
            emit(self, "slot", lambda stamp: ChangerReading(stamp, observed_slot=slot))
        return slot

    def _run_changer_motion(self, action, parameters, call):
        geometry = self._require_slot_geometry()
        return self._run_motion(action, (*self._changer_labels(), 'Up/Down'),
                                {**parameters, 'geometry': asdict(geometry)}, call)

    def _observe_xy_limits(self, observations, phase):
        limits = {}
        for name, negative, positive in (('Changer (X)', 4, 5), ('Changer (Y)', 5, 6)):
            limits[name] = tuple(self._client.check_internal_status(self._axes[name], bit) for bit in (negative, positive))
        observations.append(dict(phase=phase, switches=limits))
        if any(value not in {(0, 1), (1, 1), (1, 0)} for value in limits.values()):
            raise HardwareError('The original XY limit switches must give consistent binary readbacks.')
        observer = getattr(self._client, "_twin_observer", None)
        if observer is not None:
            for name, switches in limits.items():
                self._client._observe_twin("limits", self._axes[name], switches, phase)
        return limits

    def _legacy_hole_from_counts(self, counts):
        return float(convert_position_to_hole(counts, self._client.config.slot_min,
                                             self._client.config.slot_max, self._client.config.one_step))

    def goto_hole(self, *, hole: float) -> float:
        if self._station_baud is None:
            def move_legacy(_observations):
                result = self._client.changer_motor_to_hole(self._axes['Changer (X)'], float(hole), wait_for_stop=True)
                self._require_move_success(f'move changer to hole {hole}', result)
                self._require_target(result)
                return self._legacy_hole_from_counts(result.final_position)
            return self._run_motion('goto_hole', ('Changer (X)',), {'kwargs': {'hole': hole}, 'args': []}, move_legacy)

        self._require_slot_reference()
        geometry = self._slot_geometry
        if isinstance(hole, bool) or not isinstance(hole, (int, float)) or not math.isfinite(hole) or int(hole) != hole:
            raise HardwareError('Select a whole numbered station slot.')
        slot = int(hole)
        labels = self._changer_labels()
        names = (*labels, 'Up/Down')
        offset = self._client.config.sample_hole_alignment_offset
        if geometry.use_xy_table:
            targets_xy = dict(zip(labels, geometry.xy_target(slot)))
            if self._slot_from_readbacks(targets_xy, observed=False) != slot:
                raise HardwareError('The XY targets must identify the selected calibrated slot.')
        else:
            geometry.chain_reference_counts(slot, offset)
            targets_xy = None

        def move(observations):
            self._require_slot_reference()
            initial = self._observe_stopped(names, observations, 'before_move')
            self._require_lift_clearance(initial)
            targets = targets_xy
            if targets is None:
                counts = geometry.chain_target(slot, initial['Changer (X)'], offset)
                targets = {'Changer (X)': counts}
                if self._slot_from_readbacks(targets, observed=False) != slot:
                    raise HardwareError('The chain target must identify the selected calibrated slot.')
            observations.append(dict(phase='command_targets', counts=targets))
            emit(self, "slot_request", lambda stamp: ChangerReading(
                stamp, requested_slot=slot, transfer_phase="move_to_slot",
            ), kind=ValueKind.REQUESTED)
            for name, target in targets.items():
                result = self._client.move_motor(self._axes[name], target, self._client.config.changer_speed,
                                                wait_for_stop=False)
                self._require_move_success(f'move {name} to slot {slot}', result)
            for name in targets:
                self._client.wait_for_motor_stop(self._axes[name])
            final = self._observe_stopped(names, observations, 'after_move')
            self._require_lift_clearance(final)

            def missed(tolerance):
                return any(abs(final[name] - target) > tolerance for name, target in targets.items())

            reach = abs(geometry.one_step) * .02
            if geometry.use_xy_table:
                if missed(reach):  # VB6 ChangerMotortoHole repeats a miss at half speed.
                    for name, target in targets.items():
                        self._client.move_motor(self._axes[name], target, round(.5 * self._client.config.changer_speed))
                    final = self._observe_stopped(names, observations, 'after_retry')
                    self._require_lift_clearance(final)
                reach = geometry.xy_reach()
            if self._slot_from_readbacks(final, observed=False) != slot or missed(reach):
                raise HardwareError('Stopped changer readbacks do not match the selected calibrated slot.')
            return float(slot)

        try:
            result = self._run_changer_motion('goto_hole', {'slot': slot, 'xy_targets': targets_xy}, move)
        except Exception:
            self._reference_connection_id = None
            raise
        emit(self, "slot_verified", lambda stamp: ChangerReading(
            stamp, requested_slot=slot, observed_slot=slot, transfer_phase="slot_verified", reference_verified=True,
        ))
        return result

    def read_hole(self, axis: str) -> float:
        self._require_connected()
        if axis != "Changer (X)":
            raise ValueError(f"Reading hole is only supported on Changer (X), got '{axis}'.")
        if self._station_baud is None:
            return self._legacy_hole_from_counts(self._client.read_position(self._axes[axis]))
        with self._state_lock:
            if self._operation_active:
                raise HardwareError('Wait for the active diagnostic motion before reading the slot.')
            self._require_slot_reference()
            with self._client._io_lock:
                positions = {name: self._client.read_position(self._axes[name]) for name in self._changer_labels()}
            return float(self._slot_from_readbacks(positions))

    def reference_chain_slot(self, *, hole: int, empty_rod_confirmed: bool = False) -> int:
        geometry = self._require_slot_geometry()
        if geometry.use_xy_table or empty_rod_confirmed is not True or type(hole) is not int:
            raise HardwareError('Confirm the empty rod and physical chain slot before establishing the chain reference.')
        offset = self._client.config.sample_hole_alignment_offset
        target = geometry.chain_reference_counts(hole, offset)
        connection_id = self._client._connection_id
        if self._slot_from_readbacks({'Changer (X)': target}, observed=False) != hole:
            raise HardwareError('The chain reference counts must identify the confirmed slot.')
        names = ('Changer (X)', 'Up/Down')
        self._reference_connection_id = None

        def reference(observations):
            initial = self._observe_stopped(names, observations, 'before_reference')
            self._require_lift_clearance(initial)
            tolerance = abs(geometry.one_step) * .02
            self._client.relabel_pos(self._axes['Changer (X)'], target, tolerance=min(10, tolerance))
            final = self._observe_stopped(names, observations, 'after_reference')
            self._require_lift_clearance(final)
            if abs(final['Changer (X)'] - target) > tolerance or self._slot_from_readbacks(final) != hole:
                raise HardwareError('Stopped chain counts do not verify the confirmed reference slot.')
            return hole

        result = self._run_changer_motion('reference_chain_slot',
            dict(slot=hole, target_counts=target, empty_rod_confirmed=True), reference)
        self._reference_connection_id = connection_id
        emit(self, "reference_reset", lambda stamp: ChangerReading(stamp, observed_slot=result, reference_verified=True))
        return result

    @_guard_dc_motor_motion
    def home_to_top(self) -> None:
        self._require_connected()
        result = self._client.home_to_top(self._axes["Up/Down"])
        self._require_move_success("home Up/Down to top", result)

    def home_xy_to_center(self, *, empty_rod_confirmed: bool = False) -> tuple[int, int]:
        names = ('Changer (X)', 'Changer (Y)', 'Up/Down')

        def home(_observations):
            x_res, y_res = self._client.home_xy_to_center(*(self._axes[name] for name in names))
            self._require_move_success('home Changer (X) to center', x_res)
            self._require_move_success('home Changer (Y) to center', y_res)
            return int(x_res.final_position), int(y_res.final_position)

        if self._station_baud is None:
            return self._run_motion('home_xy_to_center', names, {'args': [], 'kwargs': {}}, home)
        geometry = self._require_slot_geometry()
        if not geometry.use_xy_table or empty_rod_confirmed is not True:
            raise HardwareError('Confirm the empty rod before referencing the imported XY station.')
        connection_id = self._client._connection_id
        self._reference_connection_id = None

        def reference(observations):
            self._observe_stopped(names, observations, 'before_home')
            self._observe_xy_limits(observations, 'before_home_limits')
            home(observations)
            stopped = self._observe_stopped(names, observations, 'after_home')
            self._require_lift_clearance(stopped)
            positions = tuple(stopped[name] for name in names[:2])
            switches = self._observe_xy_limits(observations, 'home_limits')
            if any(value != (1, 0) for value in switches.values()) or any(
                    abs(actual - expected) > abs(geometry.one_step) * .02
                    for actual, expected in zip(positions, geometry.xy_home)):
                raise HardwareError('XY limits and stopped counts must match the original calibrated home.')
            return positions

        result = self._run_changer_motion('home_xy_to_center', {'empty_rod_confirmed': True}, reference)
        self._reference_connection_id = connection_id
        emit(self, "reference_reset", lambda stamp: ChangerReading(stamp, reference_verified=True, transfer_phase="xy_home"))
        return result

    def move_xy_to_corner(self) -> tuple[int, int]:
        names = ('Changer (X)', 'Changer (Y)', 'Up/Down')

        def corner(_observations):
            x_res, y_res = self._client.move_xy_to_corner(*(self._axes[name] for name in names))
            self._require_move_success('move Changer (X) to corner', x_res)
            self._require_move_success('move Changer (Y) to corner', y_res)
            return int(x_res.final_position), int(y_res.final_position)

        if self._station_baud is None:
            return self._run_motion('move_xy_to_corner', names, {'args': [], 'kwargs': {}}, corner)
        if self.use_xy_table is not True:
            raise HardwareError('The loading corner requires the original XY station.')
        self._require_slot_reference()

        def move(observations):
            self._require_slot_reference()
            self._require_lift_clearance(self._observe_stopped(names, observations, 'before_corner'))
            self._observe_xy_limits(observations, 'before_corner_limits')
            corner(observations)
            stopped = self._observe_stopped(names, observations, 'after_corner')
            self._require_lift_clearance(stopped)
            limits = self._observe_xy_limits(observations, 'corner_limits')
            if any(value != (0, 1) for value in limits.values()):
                raise HardwareError('Both stopped XY axes must remain at their negative loading-corner limits.')
            return tuple(stopped[name] for name in names[:2])

        return self._run_changer_motion('move_xy_to_corner', {}, move)

    def reload_xy_positions(self, geometry):
        self._slot_geometry = geometry

    def set_lift_observer(self, report):
        """Share the motion worker's readings without polling the drive from another thread."""
        def observe(axis, _time, position):
            if axis == self._axes['Up/Down']:
                report(position)
        self._client.set_position_observer(observe if report else None)

    def read_alignment_position(self):
        """Read stopped X, Y and lift counts, including while sighting a cup."""
        from rapidpy_common.motor_diagnostic_safety import POSITION_JITTER
        self._require_connected()
        if not self._require_slot_geometry().use_xy_table:
            raise HardwareError('Alignment needs the XY table.')
        with self._state_lock:
            if self._operation_active:
                raise HardwareError('Wait for the motors to stop.')
            positions = {}
            for name in (*self._changer_labels(), 'Up/Down'):
                positions[name], velocity = self._client.read_registers(self._axes[name], (1, 7))
                if velocity != 0:
                    # A drive holding its place can report a little velocity. VB6 calls an
                    # axis stopped when readings 0.1 s apart agree within 5 counts.
                    time.sleep(.1)
                    again, _velocity = self._client.read_registers(self._axes[name], (1, 7))
                    if abs(again - positions[name]) > POSITION_JITTER:
                        raise HardwareError('Wait for the motors to stop.')
                    positions[name] = again
            z = positions['Up/Down']
            if z >= 0 or self._client.check_internal_status(self._axes['Up/Down'], 4) == 1:
                self._require_lift_clearance(positions)
                # A shallow view can still be on the switch. Home again before moving XY.
                if z > -POSITION_JITTER:
                    z = 0
            return positions['Changer (X)'], positions['Changer (Y)'], z

    def view_depth_limit(self):
        from .tray_survey import SurveySettings
        return self._client.config.sample_bottom + SurveySettings().start_above

    def lower_tube_to_view(self, depth_counts: int) -> int:
        """Bring the tube to the view height over a verified cup, from the top or from a lower view.

        Going down stops at the first contact. Going up rises slowly at full torque.
        """
        from rapidpy_common.motor_diagnostic_safety import POSITION_JITTER
        from .tray_survey import LIMIT_TOLERANCE, SurveySettings
        self._require_slot_reference()
        config, lift = self._client.config, self._axes['Up/Down']
        if not self._slot_geometry.use_xy_table or not self._lift_counts_per_cm:
            raise HardwareError('Check the XY table and lift scale.')
        _check_view_depth(depth_counts, self.view_depth_limit())
        pickup = round(config.pickup_torque_throttle * config.updown_torque_factor)
        full = math.floor(config.updown_torque_factor)
        if not 0 < pickup < full:
            raise HardwareError('Check the pickup torque. It must be lower than the travel torque.')
        names = (*self._changer_labels(), 'Up/Down')

        def lower(observations):
            self._require_slot_reference()
            initial = self._observe_stopped(names, observations, 'before_view')
            start = initial['Up/Down']
            lowered = start < -POSITION_JITTER
            if lowered:
                # Already sighting a cup. X and Y never move while the tube is down,
                # so the cup is checked again below and the tube goes on from here.
                if start < self.view_depth_limit() - LIMIT_TOLERANCE:
                    raise HardwareError('The tube is below the viewing limit. Use Raise to top.')
            else:
                self._require_lift_clearance(initial)
            try:
                cup = self._slot_from_readbacks(initial)
            except ValueError as exc:
                raise HardwareError('The tray is between cups. Move to a cup first.') from exc
            if self._slot_geometry.is_empty(cup):
                raise HardwareError(f'The tube cannot come down over hole {cup}.')
            if depth_counts == 0 and lowered:
                raise HardwareError('Use Raise to top to bring the tube up.')
            if depth_counts == 0 or (lowered and abs(depth_counts - start) <= ARRIVED):
                return start
            if depth_counts > start:
                # Higher than now: rise slowly at full torque. Nothing is in the way going up.
                self._client.set_torques(lift, full, full, full, full)
                raised = self._client.move_motor(lift, depth_counts, self._survey_speed(SurveySettings().creep_cm_s)[1])
                final = self._observe_stopped(names, observations, 'after_view')
                if abs(final['Up/Down'] - depth_counts) > ARRIVED or abs(raised.final_position - depth_counts) > LIMIT_TOLERANCE:
                    raise HardwareError('The tube did not reach the view height. Use Raise to top.')
                self._require_same_cup(final, cup)
                return final['Up/Down']
            if self._client.read_telemetry(lift).actual_torque is None:
                raise HardwareError('The lift did not report its torque. The tube stayed up.')
            try:
                self._client.set_torques(lift, pickup, pickup, pickup, pickup)
                touch = self._lower_to_contact(lift, depth_counts, SurveySettings().approach_cm_s, pickup, [])
            finally:
                # Hold the measured position before restoring torque. Never push through contact.
                self._client.enable_driver(lift)
                self._client.set_torques(lift, full, full, full, full)
            final = self._observe_stopped(names, observations, 'after_view')
            position = final['Up/Down']
            observations.append(dict(cup=cup, touch=asdict(touch)))
            self._require_same_cup(final, cup)
            # The drive can settle a few tens of counts short of its target: on 18 December
            # 23 counts, with the torque falling from -4165 to -1200. A tube that met
            # something stops pressing harder than it travelled, so that still stops the run.
            short = position - depth_counts
            pressing = (touch.torque is not None and touch.free_torque is not None and abs(touch.torque)
                        - abs(touch.free_torque) >= .08 * pickup * .01 * config.updown_max_torque)
            if touch.contact != 'limit' or short > ARRIVED or (short >= POSITION_JITTER and pressing):
                mm = -10 * position / self._lift_counts_per_cm
                raise HardwareError(f'The tube touched something {mm:.1f} mm below the top over cup {cup}. '
                                    'Raise it and check the cup.')
            return position

        return self._run_changer_motion('lower_tube_to_view', dict(depth_counts=depth_counts), lower)

    def _require_same_cup(self, readbacks, cup):
        try:
            stopped_cup = self._slot_from_readbacks(readbacks)
        except ValueError:
            stopped_cup = None
        if stopped_cup != cup:
            raise HardwareError(f'The tray moved away from cup {cup}. Raise the tube and check the tray.')

    def read_xy_position(self):
        """Read both stopped axes and prove clearance, including before alignment homing."""
        self._require_connected()
        if not self._require_slot_geometry().use_xy_table:
            raise HardwareError('Alignment needs the XY table.')
        with self._state_lock:
            if self._operation_active:
                raise HardwareError('Wait for the motors to stop.')
            labels = self._changer_labels()
            # _observe_stopped sends stop commands. This is a read-only check.
            positions = {}
            for name in (*labels, 'Up/Down'):
                positions[name], velocity = self._client.read_registers(self._axes[name], (1, 7))
                if velocity != 0:
                    raise HardwareError('Wait for the motors to stop.')
            self._require_lift_clearance(positions)
            return tuple(positions[name] for name in labels)

    def move_xy_to(self, x, y, *, tube_down=False):
        return self._move_xy(x, y, relative=False, speed=self._client.config.changer_speed, tube_down=tube_down)

    def jog_xy(self, dx, dy, *, speed=None, tube_down=False):
        if any(type(v) is not int or abs(v) > XY_JOG_MAX for v in (dx, dy)):
            raise HardwareError(f'Jog by at most {XY_JOG_MAX} counts.')
        if speed is None:
            speed = self._client.config.changer_speed
        return self._move_xy(dx, dy, relative=True, speed=speed, tube_down=tube_down)

    def _lift_ready_for_xy(self, positions, tube_down):
        """The tube is at the top, or, for alignment, held above the tray bottom."""
        from rapidpy_common.motor_diagnostic_safety import POSITION_JITTER
        if tube_down and positions['Up/Down'] < -POSITION_JITTER:
            check_tube_above_tray(positions['Up/Down'], self._client.config.sample_bottom, self._lift_counts_per_cm)
        else:
            self._require_lift_clearance(positions)

    def _move_xy(self, x, y, *, relative, speed, tube_down=False):
        from rapidpy_common.motor_diagnostic_safety import POSITION_JITTER
        self._require_slot_reference()
        geometry, controller = self._slot_geometry, self._client.config
        if not geometry.use_xy_table or any(type(v) is not int for v in (x, y, speed)) or speed <= 0:
            raise HardwareError('Check the XY table, counts and speed.')
        speed = min(speed, controller.changer_speed)
        if not relative:
            check_xy_target(geometry, controller, x, y)
        labels = self._changer_labels()
        names = (*labels, 'Up/Down')
        sent = []

        def move(observations):
            self._require_slot_reference()
            initial = self._observe_stopped(names, observations, 'before_move')
            self._lift_ready_for_xy(initial, tube_down)
            targets = {name: initial[name] + value if relative else value
                       for name, value in zip(labels, (x, y))}
            check_xy_target(geometry, controller, *targets.values())
            self._observe_xy_limits(observations, 'before_move_limits')
            observations.append(dict(phase='command_targets', counts=targets))
            moving = [name for name in labels if targets[name] != initial[name]]
            sent.append(True)
            for name in moving:
                result = self._client.move_motor(self._axes[name], targets[name], speed, wait_for_stop=False)
                self._require_move_success(f'move {name}', result)
            for name in moving:
                self._client.wait_for_motor_stop(self._axes[name])
            final = self._observe_stopped(names, observations, 'after_move')
            if abs(final['Up/Down'] - initial['Up/Down']) > POSITION_JITTER:
                raise HardwareError('The tube moved while the tray moved. Raise it and check the tray.')
            self._lift_ready_for_xy(final, tube_down)
            self._observe_xy_limits(observations, 'after_move_limits')
            if any(abs(final[name] - targets[name]) > geometry.xy_reach() for name in labels):
                raise HardwareError('The tray stopped too far from the requested position.')
            return tuple(final[name] for name in labels)

        try:
            return self._run_changer_motion('jog_xy' if relative else 'move_xy_to',
                                            dict(x=x, y=y, speed=speed, tube_down=tube_down), move)
        except Exception:
            if sent:  # A refused target moved nothing, so the reference still holds.
                self._reference_connection_id = None
            raise

    def _run_sample_lift(self, action, parameters, command, *, pickup=False):
        if self._station_baud is None:
            def legacy(_observations):
                result = command()
                self._require_move_success(action, result)
                self._require_target(result)
                return result.target, result.final_position, result.success
            return self._run_motion(action, ('Up/Down',), parameters, legacy)
        self._require_slot_reference()
        names = (*self._changer_labels(), 'Up/Down')

        def lift(observations):
            self._require_slot_reference()
            initial = self._observe_stopped(names, observations, 'before_lift')
            self._require_lift_clearance(initial)
            slot = self._slot_geometry.specimen_slot(self._slot_from_readbacks(initial))
            result = command()
            self._require_move_success(action, result)
            final = self._observe_stopped(names, observations, 'after_lift')
            position = final['Up/Down']
            if self._slot_from_readbacks(final) != slot or self._client.check_internal_status(self._axes['Up/Down'], 4) != 0:
                raise HardwareError('The original specimen slot and lowered lift must remain verified.')
            if pickup:
                # Pickup stops on specimen contact, above the programmed bottom.
                if not self._client.config.sample_bottom < position < 0 or abs(position - result.final_position) > 150:
                    raise HardwareError('Pickup contact was outside the calibrated specimen lift range.')
            elif abs(position - result.target) > 150:
                raise HardwareError('Lift stopped short of the calibrated drop-off target.')
            return result.target, position, True

        return self._run_changer_motion(action, parameters, lift)

    def sample_pickup(self) -> tuple[int, int, bool]:
        return self._run_sample_lift('sample_pickup', {'args': [], 'kwargs': {}},
                                     lambda: self._client.sample_pickup(self._axes['Up/Down']), pickup=True)

    def sample_dropoff(self, use_xy_table: bool | None = None) -> tuple[int, int, bool]:
        mode = self.use_xy_table if self._station_baud is not None else use_xy_table
        if self._station_baud is not None and (type(mode) is not bool or
                (use_xy_table is not None and use_xy_table is not mode)):
            raise HardwareError('The drop-off mode must match the imported station.')
        use_xy = bool(mode) if mode is not None else True
        if self._station_baud is not None:
            config = self._client.config
            target = sample_dropoff_position(config.sample_bottom, config.sample_height, use_xy_table=use_xy)
            if not config.sample_bottom < target < 0:
                raise HardwareError('The configured specimen height places drop-off outside the lift envelope.')
        return self._run_sample_lift('sample_dropoff', {'use_xy_table': use_xy},
            lambda: self._client.sample_dropoff(self._axes['Up/Down'], use_xy_table=use_xy))

    def check_station_homing(self) -> bool:
        """Whether this station homes an XY table, or why it can't be homed."""
        if self._station_baud is None:
            raise HardwareError('Import the station INI before homing the motors.')
        if self.use_xy_table:
            self._require_slot_geometry()
        return bool(self.use_xy_table)

    def homing_layout(self):
        from .dialogs.homing_scene import HomingLayout
        return HomingLayout.from_station(self._slot_geometry, self._client.config, self._lift_counts_per_cm)

    def home_station(self, report, *, empty_rod_confirmed, track=None):
        """VB6's startup homing: lift to the top switch, then XY to center. Then free the ports.

        ``track`` gets ('stage', 'lift' or 'xy') and each ('lift', 'x' or 'y', counts) read on the way.
        """
        xy = self.check_station_homing()
        if empty_rod_confirmed is not True:
            raise HardwareError('Confirm the empty glass tube before homing.')
        track = track or (lambda _what, _value: None)
        axes = {self._axes[label].name: name for label, name in
                (('Up/Down', 'lift'), ('Changer (X)', 'x'), ('Changer (Y)', 'y')) if label in self._axes}
        self._client.set_position_observer(lambda axis, _time, counts: track(axes[axis.name], counts))
        try:
            report('Homing vertical motor…')
            track('stage', 'lift')
            self.connect_for_survey()
            self.home_to_top()
            if xy:
                report('Homing XY table…')
                track('stage', 'xy')
                self.home_xy_to_center(empty_rod_confirmed=True)
        except Exception as exc:
            try:
                self.finish_tray_survey()
            except HardwareError as left:
                raise HardwareError(f'{exc} {left}') from exc
            raise
        finally:
            self._client.set_position_observer(None)
        self.finish_tray_survey()

    def check_tray_survey(self):
        """Cup positions and pickup height for a survey, or why this station can't run one."""
        geometry = self._require_slot_geometry()
        config = self._client.config
        if not geometry.use_xy_table:
            raise HardwareError('The tray survey needs the XY table.')
        if not self._lift_counts_per_cm:
            raise HardwareError('Import the station INI. The survey needs the lift scale, UpDownMotor1cm.')
        if not config.sample_bottom < self._sample_top < 0:
            raise HardwareError('Import the station INI. The survey needs SampleTop above SampleBottom.')
        return {slot: (x, y) for slot, x, y in geometry.xy_positions if not geometry.is_empty(slot)}

    def connect_for_survey(self):
        self.connect(self._port, self._station_baud)

    def start_tray_survey(self, *, empty_rod_confirmed):
        self.check_tray_survey()
        self.connect_for_survey()
        sample = self._client.read_telemetry(self._axes['Up/Down'])
        if sample.actual_torque is None:
            raise HardwareError('The lift drive did not report its torque, so the tube can’t feel the tray. Nothing moved.')
        if empty_rod_confirmed is not True:
            raise HardwareError('Confirm the empty tube and tray before the survey.')
        self.home_to_top()
        self.home_xy_to_center(empty_rod_confirmed=empty_rod_confirmed)

    def finish_tray_survey(self):
        """Close the motor ports, unless an unverified stop still needs them."""
        if self._safety_store.pending() is not None:
            raise HardwareError('Open DC Motors and use Recover: Verify Stopped before moving anything.')
        if self.is_connected():
            self.disconnect()

    def survey_cup(self, cup, settings, traces):
        """Move over one cup, touch its floor with the empty tube, and raise the lift."""
        from .tray_survey import RETREAT, CupReading
        self.goto_hole(hole=cup)
        self._slot_geometry.specimen_slot(cup)
        config, lift, names = self._client.config, self._axes['Up/Down'], (*self._changer_labels(), 'Up/Down')
        touches, seen = [], {}

        def home(observations, phase):
            raised = self._client.home_to_top(lift)
            self._require_move_success('raise the lift', raised)
            seen['top'] = raised.final_position
            stopped = self._observe_stopped(names, observations, phase)
            self._require_lift_clearance(stopped)
            if self._slot_from_readbacks(stopped) != cup:
                raise HardwareError(f'The table moved away from cup {cup} during the touch.')

        def touch(observations):
            self._require_slot_reference()
            initial = self._observe_stopped(names, observations, 'before_touch')
            self._require_lift_clearance(initial)
            if self._slot_from_readbacks(initial) != cup:
                raise HardwareError(f'The table is not at cup {cup}.')
            seen['xy'] = tuple(initial[name] for name in self._changer_labels())
            pickup = round(config.pickup_torque_throttle * config.updown_torque_factor)
            full = math.floor(config.updown_torque_factor)
            start, limit = config.sample_bottom + settings.start_above, config.sample_bottom - settings.search_below

            def lift_off(position):
                self._client.set_torques(lift, full, full, full, full)
                raised = self._client.move_motor(lift, position, self._survey_speed(settings.creep_cm_s)[1])
                if abs(raised.final_position - position) > 150:
                    raise HardwareError(f'The lift did not rise off cup {cup}.')
                self._client.set_torques(lift, pickup, pickup, pickup, pickup)

            try:
                self._client.set_torques(lift, pickup, pickup, pickup, pickup)
                early = self._lower_to_contact(lift, start, settings.approach_cm_s, pickup, traces)
                if early.contact != 'limit':
                    # The tray is higher than planned, or something is in the cup.
                    if early.position > self._sample_top:
                        raise HardwareError(f'The tube met something above cup {cup}, at {early.position:,} counts.')
                    lift_off(early.position + RETREAT)
                for _ in range(settings.touches):
                    touches.append(self._lower_to_contact(lift, limit, settings.creep_cm_s, pickup, traces))
                    if touches[-1].contact == 'limit':
                        break
                    lift_off(touches[-1].position + RETREAT)
            finally:
                # Hold where it is before restoring full torque, so it never presses harder.
                self._client.enable_driver(lift)
                self._client.set_torques(lift, full, full, full, full)
            home(observations, 'after_touch')
            return [asdict(entry) for entry in touches]

        self._run_changer_motion('survey_cup', dict(cup=cup, settings=asdict(settings)), touch)
        return CupReading(cup, tuple(touches), seen['xy'], seen['top'])

    def _survey_speed(self, cm_s):
        """Counts per second and the drive's raw velocity, never above VB6's slow lift speed."""
        config = self._client.config
        rotation, one_rps = abs(config.turning_motor_full_rotation), abs(config.turning_motor_1rps)
        scale = one_rps / rotation if rotation and one_rps else 2000.
        raw = min(round(cm_s * self._lift_counts_per_cm * scale), int(config.lift_speed_slow))
        return raw / scale, raw

    def _lower_to_contact(self, lift, target, cm_s, torque_percent, traces):
        from .tray_survey import ContactDetector, Touch
        speed, raw = self._survey_speed(cm_s)
        detector = ContactDetector(target, speed, torque_percent * .01 * self._client.config.updown_max_torque)
        samples = []
        traces.append(samples)
        begun = time.monotonic()
        start = self._client.read_position(lift)
        if target >= start:
            raise HardwareError('The tube can only search downward.')
        self._client.move_motor(lift, target, raw, wait_for_stop=False)
        try:
            while not (contact := detector.add(self._survey_sample(lift, samples))):
                if time.monotonic() - begun > 10 + 3 * (start - target) / speed:
                    raise HardwareError('The lift took too long to come down.')
            if contact == 'no motion':
                raise HardwareError('The lift did not move down.')
        finally:
            self._client.stop_holding(lift)
        position = self._client.read_position(lift)
        for _ in range(20):
            previous = position
            time.sleep(.05)
            position = self._client.read_position(lift)
            if abs(position - previous) < 3:
                break
        self._client.enable_driver(lift)  # Target the measured position, so the tube stops pressing.
        return Touch(contact, position, samples[-1].torque, detector.free_torque,
                     datetime.now(timezone.utc).isoformat(timespec='milliseconds'))

    def _survey_sample(self, lift, samples):
        from .tray_survey import LiftSample
        self._client._check_motion_cancel(lift)
        reading = self._client.read_telemetry(lift)
        self._client._notify_position(lift, reading.actual_position)
        samples.append(LiftSample(reading.timestamp, reading.actual_position, reading.target_position,
                                  reading.velocity_1 or reading.velocity_2, reading.actual_torque,
                                  reading.position_error))
        if len(samples) >= 5 and all(sample.torque is None for sample in samples[-5:]):
            raise HardwareError('The lift drive stopped reporting its torque.')
        return samples[-1]

    def run_rod_scan(self, plan, readings, evidence, *, bridge, port, operator, cancelled):
        """Borrow the accepted motor station for one operator-mounted rod scan."""
        from .rod_calibration import RodReading, plan_rod_scan, scan_rod
        if not isinstance(bridge, SusceptibilityBackendAdapter) or plan != plan_rod_scan(
                plan.request, coil=bridge._cfg.coil_position, travel_limit=self._client.config.meas_pos,
                counts_per_cm=plan.counts_per_cm,
                moment_factor_cgs=bridge._cfg.moment_factor_cgs):
            raise HardwareError('Restore the accepted susceptibility bridge and rod scan plan.')

        def execute(move, home, orient):
            def sample(target):
                home()
                self._client._check_motion_cancel()
                zero = bridge.zero()
                return RodReading(target, move(target, 1), bridge.measure(), zero)

            return scan_rod(plan, sample, readings, cancelled=cancelled)

        return self._run_mounted_rod(plan, readings, evidence, bridge, bridge.test_connection, 'bridge',
            'susceptibility_rod_scan', port, operator, cancelled, execute, min(plan.positions), max(plan.positions),
            timeout_s=360 + 30 * len(plan.positions))

    def run_squid_rod_scan(self, plan, readings, evidence, *, squid, config, operator, cancelled):
        """Measure independent SQUID readings at positions verified by the routed lift."""
        from .hardware_contracts import _build_motor_controller_config
        from .squid_rod_calibration import plan_squid_rod, scan_squid_rod, coil_factors
        if (not isinstance(squid, SquidBackendAdapter) or asdict(squid._cfg) != asdict(config.squid)
                or config.squid.range_label != '1×'
                or self._client.config != _build_motor_controller_config(config)
                or plan != plan_squid_rod(plan.request, zero_pos=config.motion.zero_pos, meas_pos=config.motion.meas_pos,
                    counts_per_cm=config.motor_station.lift_counts_per_cm,
                    axis_factors_emu=coil_factors(config.calibration), settle_s=config.squid.settle_time)):
            raise HardwareError('Restore the original SQUID settings and accepted lift calibration.')

        def execute(move, home, orient):
            def sample(target):
                stopped = move(target, 0)
                self._settle_squid_scan(plan.settle_s)
                raw = squid.read_raw_xyz()
                emit(self, "squid_rod_point", lambda stamp: SquidReading(
                    stamp, role="SQUID rod scan", raw_xyz=tuple(raw), lift_raw=stopped,
                ))
                return stopped, raw

            return scan_squid_rod(plan, sample, readings, cancelled=cancelled)

        point_budget = len(plan.positions) + 2 * plan.fine_half_count + 6
        return self._run_mounted_rod(plan, readings, evidence, squid, squid.connect_for_acquisition, 'squid',
            'squid_rod_scan', config.changer.port, operator, cancelled, execute, plan.deepest_target, plan.baseline_position,
            timeout_s=360 + (30 + plan.settle_s) * point_budget)

    def _settle_squid_scan(self, settle_s):
        deadline = time.monotonic() + settle_s
        while (remaining := deadline - time.monotonic()) > 0:
            self._client._check_motion_cancel()
            time.sleep(min(.05, remaining))
        self._client._check_motion_cancel()

    def run_uchannel_scan(self, plan, readings, evidence, *, squid, config, operator, cancelled):
        from .hardware_contracts import _build_motor_controller_config
        from .uchannel import plan_uchannel_from_config, scan_uchannel
        if (not isinstance(squid, SquidBackendAdapter) or asdict(squid._cfg) != asdict(config.squid)
                or config.squid.range_label != '1×' or self._client.config != _build_motor_controller_config(config)
                or plan != plan_uchannel_from_config(plan.request, config)):
            raise HardwareError('Restore the original SQUID settings and accepted long-scan lift calibration.')

        turning_axis = self._axes['Turning']
        full_rotation = self._client.config.turning_motor_full_rotation

        def execute(move, home, orient):
            def sample(target, angle):
                stopped = move(target, 0)
                self._settle_squid_scan(plan.settle_s)
                actual_angle = convert_pos_to_angle(self._client.read_position(turning_axis), full_rotation)
                if abs(actual_angle - angle) > 5:
                    raise HardwareError('The turning axis no longer verifies the planned long-scan angle.')
                raw = squid.read_raw_xyz()
                emit(self, "uchannel_point", lambda stamp: SquidReading(
                    stamp, role="U-channel scan", raw_xyz=tuple(raw), lift_raw=stopped, angle_deg=actual_angle,
                ))
                return stopped, actual_angle, raw

            return scan_uchannel(plan, sample, orient, readings, cancelled=cancelled)

        return self._run_mounted_rod(plan, readings, evidence, squid, squid.connect_for_acquisition, 'squid',
            'uchannel_scan', config.changer.port, operator, cancelled, execute, min(plan.positions), plan.zero_target,
            timeout_s=360 + (30 + plan.settle_s) * plan.reading_budget, turn_angles=plan.angles)

    @pin_epoch
    def _run_mounted_rod(self, plan, readings, evidence, sensor, connect_sensor, sensor_name, action,
                         port, operator, cancelled, execute, lower, upper, *, timeout_s, turn_angles=()):
        from .queue_instruments import QueueInstrumentLifetime
        from .rod_calibration import RodFitError

        if (self._station_baud is None or sensor.simulated is not False or self._client._connections
                or sensor.is_connected() or not operator.strip()):
            raise HardwareError('Restore the original idle native motor station and sensor and confirm the mount.')
        port_key = QueueInstrumentLifetime.port_key
        if port_key(sensor._cfg.port) in {port_key(axis.port) for axis in self._axes.values()}:
            raise HardwareError('The rod sensor and motors need distinct native serial connections.')
        if cancelled():
            raise InterruptedError('The rod scan was canceled before connecting.')

        axes = tuple(self._axes)
        lift = self._axes['Up/Down']
        evidence[sensor_name] = asdict(sensor._cfg)
        evidence['mount_confirmed_by'] = operator
        errors = []
        fit = None
        sensor_attempted = False

        def run(observations):
            nonlocal sensor_attempted, fit
            initial = self._observe_stopped(axes, observations, 'before_rod_scan')
            self._require_lift_clearance(initial)
            full_rotation = self._client.config.turning_motor_full_rotation
            if turn_angles and abs(convert_pos_to_angle(initial['Turning'], full_rotation)) > 5:
                raise HardwareError('Verify the mounted assembly is at the accepted 0° turning reference.')
            self._client._check_motion_cancel()
            sensor_attempted = True
            connect_sensor()

            def home():
                self._require_move_success('home the calibration rod lift', self._client.home_to_top(lift))
                positions = self._observe_stopped(('Up/Down',), observations, 'rod_at_top')
                self._require_lift_clearance(positions)

            def move_to_point(target, speed_index):
                if not lower <= target <= upper:
                    raise HardwareError('Rod scan target is outside its planned travel.')
                self._client._check_motion_cancel()
                move = self._client.updown_move(lift, target, speed_index)
                self._require_move_success('position the calibration rod', move)
                stopped = self._observe_stopped(('Up/Down',), observations, 'rod_at_target')['Up/Down']
                if (abs(stopped - target) > plan.readback_tolerance
                        or self._client.check_internal_status(lift, 4) != 0):
                    raise HardwareError('The rod lift did not verify the planned scan point.')
                self._client._check_motion_cancel()
                return stopped

            def orient(angle):
                if angle not in turn_angles:
                    raise HardwareError('The requested turn is outside the planned scan angles.')
                home()
                axis = self._axes['Turning']
                actual = convert_pos_to_angle(self._client.read_position(axis), full_rotation)
                if abs(actual - angle) > 5:
                    self._client._check_motion_cancel()
                    self._require_move_success('set the long-scan turn angle', self._client.turning_motor_rotate(axis, angle))
                recent = self._observe_stopped(('Turning', 'Up/Down'), observations, 'scan_at_angle')
                self._require_lift_clearance(recent)
                if abs(convert_pos_to_angle(recent['Turning'], full_rotation) - angle) > 5:
                    raise HardwareError('The long-scan turning angle could not be verified.')

            try:
                try:
                    fit = execute(move_to_point, home, orient)
                except RodFitError:
                    home()
                    raise
                home()
                final = self._observe_stopped(axes, observations, 'after_rod_scan')
                self._require_lift_clearance(final)
                stationary = set(axes) - ({'Up/Down', 'Turning'} if turn_angles else {'Up/Down'})
                if any(final[name] != initial[name] for name in stationary):
                    raise HardwareError('A stationary axis changed position during the rod scan.')
                if turn_angles and abs(convert_pos_to_angle(final['Turning'], full_rotation)) > 5:
                    raise HardwareError('The turning axis did not return to its verified 0° reference.')
                evidence['final_stopped_positions'] = final
                return asdict(fit)
            finally:
                observations.append(dict(phase='rod_readings', samples=[asdict(reading) for reading in readings]))

        previous_cancel = self._cancel_check
        try:
            self.set_cancel_check(cancelled)
            self.connect(port, self._station_baud)
            evidence['motor_profile'] = self._safety_profile()
            parameters = dict(plan=asdict(plan), mount_confirmed_by=operator)
            parameters[sensor_name] = evidence[sensor_name]
            self._run_motion(action, axes, parameters, run, timeout_s=timeout_s)
        except Exception as exc:
            errors.append(str(exc) or type(exc).__name__)
        finally:
            self.set_cancel_check(previous_cancel)
            if sensor_attempted:
                try:
                    sensor.disconnect()
                    evidence[f'{sensor_name}_closed'] = True
                except Exception as exc:
                    errors.append(f'{sensor_name.capitalize()} close failed. {exc}')
            try:
                pending = self._safety_store.pending()
                if pending is not None:
                    evidence['pending_motion_record'] = pending['token']
                    errors.append('Use Recover Verify Stopped in DC Motors before further motion.')
                elif self.is_connected():
                    self.disconnect()
                    evidence['motor_closed'] = True
            except Exception as exc:
                errors.append(f'Motor settlement failed. {exc}')
        if errors:
            raise HardwareError(' '.join(errors))
        return fit

    def read_telemetry(self, axis: str) -> MotorTelemetry:
        axis_cfg = self._axes.get(axis)
        if axis_cfg is None:
            raise ValueError(f"Unknown axis '{axis}'.")
        self._require_connected()
        sample = self._client.read_telemetry(axis_cfg)
        return MotorTelemetry(
            timestamp=sample.timestamp,
            axis_name=axis,
            target_position=sample.target_position,
            actual_position=sample.actual_position,
            position_error=sample.position_error,
            velocity_1=sample.velocity_1,
            velocity_2=sample.velocity_2,
            actual_torque=sample.actual_torque,
        )

    def status(self) -> str:
        if self._simulated:
            return "No-comm adapter active"
        if self._connected:
            if self.operation_active:
                return 'Motor operation active; waiting for verified cleanup.'
            if self.can_recover_pending:
                return 'Recovery required: verify the original motor axes stopped.'
            if self._status.startswith('Asynchronous move'):
                return self._status
            connected = f"Connected to {self.wiring_summary or self._port}:{self._baud}"
            if self._station_baud is not None and not self.can_address_slots:
                reference = 'Set the physical chain reference.' if self.use_xy_table is False else 'Home the XY station.'
                return f'{connected}. {self._slot_error or reference}'
            return connected
        return "DC motor adapter ready (disconnected)"


class VacuumBackendAdapter(_BaseBackend, VacuumBackend):
    """Native vacuum with serial diagnostics, queue control and manual MCC OFF."""

    def __init__(self, cfg: VacuumConfig | None = None, *, daq_factory=None) -> None:
        super().__init__(simulated=False)
        self._cfg = copy.deepcopy(cfg or VacuumConfig())
        self.pressure_telemetry_available = False
        self._communication_logger = CommunicationLogger(
            "VACUUM", port=str(self._cfg.port)
        )
        self._pump_only_controller: VacuumController | None
        self._pump_only_controller = None
        self._status = "Vacuum transport not connected"
        from rapidpy_common.hardware_safety import HardwareSafetyStore, default_safety_path
        self._safety_store = HardwareSafetyStore(default_safety_path())
        self._hold_session = None
        self._queue_binding = None
        self._mcc_release_transport = None
        self._state_lock = threading.RLock()
        self._operation_active = False
        self.output_state_known = False
        if not self._cfg.enabled:
            raise HardwareUnavailableError("Vacuum is disabled by the station settings.")
        self._mcc_outputs = None
        if self._cfg.mcc_outputs:
            from rapidpy_common.mcc_daq import MccDaq
            from .dac import MccVacuumOutputs
            self._mcc_outputs = MccVacuumOutputs(self._cfg.mcc_outputs, daq_factory=daq_factory or MccDaq,
                                                 require_both=not self._cfg.port.strip())
        if self._cfg.port.strip() and VacuumController is None:
            raise HardwareUnavailableError("Vacuum controller dependency is unavailable.")
        if not (self._cfg.port.strip() or self._mcc_outputs):
            raise HardwareUnavailableError("Vacuum serial port or MCC outputs must be configured.")

    @property
    def operation_active(self):
        return self._operation_active

    @property
    def outputs_held(self):
        return bool((self._hold_session and self._hold_session.active)
                    or (self._queue_binding is not None and self._queue_binding.held)
                    or (self._mcc_release_transport is not None and self._mcc_release_transport._serial is not None))

    @property
    def manual_mcc_release_available(self):
        return self._mcc_outputs is not None

    @property
    def can_recover_pending(self):
        pending = self._safety_store.pending()
        if self.manual_mcc_release_available:
            return bool(pending and pending['profile'].get('resources', {}).get('vacuum') == self._binding()
                        and (pending['family'], pending['profile'].get('helper')) in {
                            ('queue', 'rapid_main_queue'), ('station_diagnostic', 'rapid_main_mcc_vacuum_off')})
        return bool(pending and pending['family'] == 'station_diagnostic' and
                    pending['profile'].get('helper') == 'rapid_main_vacuum')

    def _binding(self):
        binding = {'port': self._cfg.port.strip().upper(), 'baud': int(self._cfg.baud or 9600)}
        if self._cfg.mcc_outputs:
            binding['mcc_outputs'] = {output: list(channel) for output, channel in self._cfg.mcc_outputs.items()}
        return binding

    def _check_pending(self):
        from rapidpy_common.hardware_safety import HardwareSafetyError
        from rapidpy_common.startup_closeout import owner_of
        from .safety_recovery import pending_recovery_message
        if self._mcc_outputs is not None:
            raise HardwareSafetyError('Use Release / all vacuum outputs OFF for manual MCC vacuum control.')
        pending = self._safety_store.pending()
        if pending is not None:
            profile = pending['profile']
            helper = 'rapid_main_vacuum'
            if (pending['family'] != 'station_diagnostic' or profile.get('helper') != helper
                    or owner_of(pending).app_id != 'rapid_main'):
                raise HardwareSafetyError(pending_recovery_message(state=pending))
            if profile != {'helper': helper, 'resources': {'vacuum': self._binding()}}:
                raise HardwareSafetyError('Restore the original wiring (vacuum port and baud) before recovery.')
        return pending

    def _trace(self, direction: str, payload: str, detail: str) -> None:
        if direction == "TX":
            self._communication_logger.sent(payload, detail=detail)
        elif direction == "RX":
            self._communication_logger.received(payload, detail=detail)
        elif direction == "ERROR":
            self._communication_logger.error(detail, payload=payload)
        else:
            self._communication_logger.info(detail or payload)

    def _connect(self) -> None:
        from rapidpy_common.vacuum_diagnostic_safety import VacuumHoldSession
        with self._state_lock:
            if self.outputs_held:
                raise HardwareError('Release the held vacuum before changing connections.')
            self._operation_active = True
            try:
                with self._safety_store.operation_lease():
                    self._check_pending()
                    if self.is_connected():
                        return
                    controller = VacuumController(trace=self._trace)
                    try:
                        controller.connect(self._cfg.port, baudrate=int(self._cfg.baud or 9600))
                        if not controller.is_connected:
                            raise HardwareUnavailableError('Vacuum transport did not connect.')
                    except Exception as exc:
                        try:
                            controller.disconnect()
                        except Exception:
                            pass
                        raise HardwareUnavailableError(f'Vacuum connection failed at {self._cfg.port}:{self._cfg.baud}: {exc}') from exc
                    self._pump_only_controller = controller
                    self._hold_session = VacuumHoldSession(controller, store=self._safety_store, helper='rapid_main_vacuum')
                    self._hold_session.operation['owner_app'] = 'rapid_main'
                    self.output_state_known = False
                    self._status = 'Connected; vacuum outputs are unverified. Use Release / Verify Off or an explicit Pump On command.'
            finally:
                self._operation_active = False

    def connect(self):
        self._connect()

    def disconnect(self):
        with self._state_lock:
            if self._queue_binding is not None:
                raise HardwareError('The original queue owns this vacuum transport until its verified release.')
            if self.outputs_held:
                raise HardwareError('Release and verify vacuum off before disconnecting.')
            if self._pump_only_controller is not None:
                self._pump_only_controller.disconnect()
            self.output_state_known = False
            self._status = 'Vacuum transport disconnected; physical output state is unverified.'

    def communication_events(self) -> tuple[CommunicationEvent, ...]:
        return tuple(self._communication_logger.transcript.events)

    def _require_controller(self) -> VacuumController:
        controller = self._pump_only_controller
        if controller is None or not controller.is_connected:
            raise HardwareUnavailableError("Vacuum controller is not connected.")
        return controller

    def is_connected(self) -> bool:
        return bool(self._pump_only_controller and self._pump_only_controller.is_connected)

    def status(self) -> str:
        if self._queue_binding is not None:
            if (not self._queue_binding.error and self.output_state_known
                    and self._pump_only_controller._motor_powered is True
                    and self._pump_only_controller._valve_connected is False):
                return 'Queue pump ON and gripper valve OFF are acknowledged; original queue ownership is retained.'
            return self._queue_binding.error or ('Queue vacuum output state is unverified; original queue ownership is retained.'
                if not self.output_state_known else 'Queue vacuum is commanded held; original queue ownership is retained.'
                if self.outputs_held else 'Queue vacuum release is acknowledged; the queue still owns the transport.')
        if self.manual_mcc_release_available:
            return self._status if self.output_state_known else 'MCC vacuum state is unverified. Use Release / all vacuum outputs OFF.'
        if self.outputs_held:
            return 'Vacuum release is unverified; recover the original hold.' if self._hold_session.faulted else 'Vacuum commanded on; station ownership is retained until verified release.'
        if self.can_recover_pending:
            return 'Vacuum recovery is required with the original port and baud.'
        return self._status

    def set_pump(self, on: bool) -> None:
        with self._state_lock:
            self._operation_active = True
            try:
                pending = self._check_pending()
                self._require_controller()
                session = self._hold_session
                if on:
                    if session.active and not session.faulted:
                        return
                    from rapidpy_common.startup_closeout import SafetyLifecycle
                    lifecycle = SafetyLifecycle(
                        'rapid_main', store=self._safety_store,
                        recover_own=lambda state: self._recover_vacuum_hold(state, session),
                        release_held=session.close, is_holding=lambda: session.active,
                    )
                    prepared = lifecycle.prepare_output()
                    if not prepared.ok:
                        raise HardwareError(prepared.message)
                    session.start()
                    self.output_state_known = True
                else:
                    if session.active:
                        session.close()
                    elif pending is not None:
                        session.recover()
                    else:
                        session.start(enabled=False)
                    self.output_state_known = True
                    self._status = 'Vacuum valve and pump off commands acknowledged; no physical pressure telemetry.'
                emit(self, "outputs", lambda stamp: VacuumReading(
                    stamp, connected=True, pump_on=bool(on), valve_connected=bool(on),
                    pressure_telemetry_available=False, detail="Command acknowledged",
                ), kind=ValueKind.REQUESTED)
            except Exception as exc:
                self.output_state_known = False
                emit(self, "fault", lambda stamp: VacuumReading(stamp, fault=True, detail=str(exc)))
                raise
            finally:
                self._operation_active = False

    def recover_release(self):
        self.set_pump(False)

    def _recover_vacuum_hold(self, state, session):
        pending = self._check_pending()
        if pending is None or pending['token'] != state['token']:
            raise HardwareError('The unfinished operation changed. Check the Vacuum panel.')
        session.recover()

    def release_all_outputs(self):
        """Verify the configured MCC vacuum OFF without taking over queue recovery."""
        from rapidpy_common.hardware_safety import HardwareSafetyError
        from rapidpy_common.queue_safety import QueueSafetyStore
        from .queue_vacuum import MccQueueVacuumTransport, manual_vacuum_off

        with self._state_lock:
            if not self.manual_mcc_release_available or self._queue_binding is not None:
                raise HardwareSafetyError('Manual MCC vacuum OFF requires configured MCC outputs and no live queue owner.')
            self._operation_active = True
            self.output_state_known = False
            store = QueueSafetyStore(self._safety_store.path)
            try:
                with store.operation_lease():
                    binding = self._binding()
                    if binding['mcc_outputs'] != {name: list(channel) for name, channel in self._mcc_outputs.bindings.items()}:
                        raise HardwareSafetyError('Restore the original configured MCC vacuum wiring before switching outputs OFF.')
                    pending = store.pending()
                    queued = pending is not None and pending['family'] == 'queue'
                    owner = dict(helper='rapid_main_mcc_vacuum_off', resources={'vacuum': binding})
                    if queued:
                        token = pending['token']
                        store.record_manual_vacuum_off(token, binding)
                        profile = pending['profile']['stage_profiles']['vacuum']
                    elif pending is None:
                        token = store.begin('station_diagnostic', {'action': 'release', 'owner_app': 'rapid_main'}, owner)
                        profile = binding
                    elif pending['family'] == 'station_diagnostic' and pending['profile'] == owner:
                        token, profile = pending['token'], binding
                    else:
                        from .safety_recovery import pending_recovery_message
                        raise HardwareSafetyError(pending_recovery_message(state=pending))

                    if self._mcc_release_transport is None:
                        serial = VacuumController(trace=self._trace) if binding['port'] else None
                        self._mcc_release_transport = MccQueueVacuumTransport(self._mcc_outputs, serial)
                    transport = self._mcc_release_transport
                    record = manual_vacuum_off(transport, profile)
                    if transport._serial is None:
                        self._mcc_release_transport = None
                    if queued:
                        store.record_manual_vacuum_off(token, binding, record)
                    else:
                        store.finish(token, owner, record)
                    if not record.safe_state_confirmed:
                        raise HardwareSafetyError('Vacuum OFF remains unverified: ' + record.error)
                    self.output_state_known = True
                    self._status = 'Vacuum valve and pump OFF verified.'
                    if queued:
                        self._status += ' The original queue still requires station recovery.'
                    return record
            finally:
                self._operation_active = False

    def set_twin_feed(self, feed):
        super().set_twin_feed(feed)
        if self._queue_binding is not None:
            self._queue_binding.set_twin_feed(feed)

    def queue_station_binding(self):
        from .queue_vacuum import queue_vacuum_binding
        return queue_vacuum_binding(self)

    def queue_connect(self, session):
        from .queue_vacuum import MccQueueVacuumTransport, QueueVacuumBinding

        def transport():
            serial = VacuumController(trace=self._trace) if self._cfg.port.strip() else None
            return MccQueueVacuumTransport(self._mcc_outputs, serial) if self._mcc_outputs is not None else serial

        with self._state_lock:
            if self._mcc_release_transport is not None:
                raise HardwareError('Retry manual vacuum OFF to settle the original diagnostic transport.')
            self._operation_active = True
            try:
                if self._queue_binding is None:
                    self._queue_binding = QueueVacuumBinding(self, session)
                elif self._queue_binding.session is not session:
                    prior = self._queue_binding.session
                    if prior._lease is not None or prior.token != session.token or not session.is_recovery:
                        raise HardwareError('Another queue lifetime already owns this vacuum transport.')
                    self._queue_binding = QueueVacuumBinding(self, session)
                self._queue_binding.connect(transport)
            finally:
                self._operation_active = False

    def queue_set_pump(self, session, enabled, **release_checks):
        with self._state_lock:
            self._operation_active = True
            try:
                if self._queue_binding is None or self._queue_binding.session is not session:
                    raise HardwareError('Connect vacuum under its original queue lifetime first.')
                return self._queue_binding.set_enabled(enabled, **release_checks)
            finally:
                self._operation_active = False

    def queue_set_outputs(self, session, **states_and_checks):
        with self._state_lock:
            self._operation_active = True
            try:
                if self._queue_binding is None or self._queue_binding.session is not session:
                    raise HardwareError('Connect vacuum under its original queue lifetime first.')
                return self._queue_binding.set_outputs(**states_and_checks)
            finally:
                self._operation_active = False

    def queue_disconnect(self, session):
        with self._state_lock:
            self._operation_active = True
            try:
                if self._queue_binding is None or self._queue_binding.session is not session:
                    raise HardwareError('This vacuum transport is not owned by the requested queue.')
                self._queue_binding.detach()
                self._queue_binding = None
                self._hold_session = None
                self._status = 'Queue vacuum release was acknowledged before transport disconnect.'
            finally:
                self._operation_active = False

    def queue_stand_down(self, session):
        """Close a failed queue's transport without commanding the pump or valve."""
        with self._state_lock:
            session.child_store._owned()
            if self._queue_binding is None:
                return
            if self._queue_binding.session is not session:
                raise HardwareError('This vacuum transport is not owned by the requested queue.')
            self.output_state_known = False
            controller = self._pump_only_controller
            if controller is not None:
                controller.disconnect()
                if controller.is_connected or controller._serial is not None:
                    raise HardwareError('The original vacuum transport remains connected.')
            self._queue_binding = self._pump_only_controller = self._hold_session = None

    def queue_release_for_shutdown(self, session, evidence):
        with self._state_lock:
            if self._queue_binding is None or self._queue_binding.session is not session:
                raise HardwareError('Shutdown must own the original vacuum connection.')
            return self._queue_binding.release_for_shutdown(evidence)

    def queue_close_shutdown_transport(self, session, release):
        """Retain the live queue connection until both outputs verify OFF."""
        with self._state_lock:
            session.child_store._owned()
            binding = self._queue_binding
            if (binding is None or binding.session is not session
                    or (not session.is_recovery and (release is None or release is not binding.shutdown_release))):
                raise HardwareError('Original verified vacuum OFF is required to close the live queue connection.')
            self.output_state_known = False
            if self._pump_only_controller is not None:
                self._pump_only_controller.disconnect()
                if self._pump_only_controller.is_connected or self._pump_only_controller._serial is not None:
                    raise HardwareError('The original vacuum transport remains connected.')
            self._queue_binding = None
            self._hold_session = None

    def is_pump_on(self) -> bool:
        if not self.output_state_known:
            raise HardwareUnavailableError('Vacuum output state has not been acknowledged in this session.')
        if self.manual_mcc_release_available and self._queue_binding is None:
            return False
        controller = self._require_controller()
        # Diagnostic operations use the historical combined-output interface.
        # Queue transfers use the validated native transport and split states.
        powered = bool(controller._motor_powered if self._queue_binding is not None else controller.is_enabled)
        emit(self, "pump_status", lambda stamp: VacuumReading(
            stamp, connected=True, pump_on=powered, pressure_telemetry_available=False,
        ), kind=ValueKind.REQUESTED)
        return powered

    def is_valve_connected(self) -> bool:
        if not self.output_state_known:
            raise HardwareUnavailableError('Vacuum output state has not been acknowledged in this session.')
        if self.manual_mcc_release_available and self._queue_binding is None:
            return False
        controller = self._require_controller()
        connected = bool(controller._valve_connected if self._queue_binding is not None else controller.is_enabled)
        emit(self, "valve_status", lambda stamp: VacuumReading(
            stamp, connected=True, valve_connected=connected, pressure_telemetry_available=False,
        ), kind=ValueKind.REQUESTED)
        return connected

    def read_pressure(self) -> float:
        self._require_controller()
        raise HardwareUnavailableError(
            "The configured vacuum transport provides output evidence but no pressure telemetry."
        )


def build_vacuum_backend(
    cfg: VacuumConfig,
    *,
    nocomm: bool = False,
    allow_simulation_fallback: bool = False,
    squid_port: str = "",
    instrument_ports: Mapping[str, str] | None = None,
) -> VacuumBackend:
    """Build a vacuum backend for the configured mode.

    Hardware mode fails closed: adapter construction failures raise
    :class:`HardwareUnavailableError` instead of returning a simulator.
    """
    if nocomm:
        return VacuumNoCommBackend(cfg)
    port = serial_port_key(cfg.port)
    reserved = {"SQUID": squid_port, **(instrument_ports or {})}
    conflicts = [name for name, value in reserved.items() if port and port == serial_port_key(value)]
    if conflicts:
        raise HardwareUnavailableError(
            f"Vacuum serial port {port} conflicts with the configured {' and '.join(conflicts)} port. Import the station INI "
            "or set the vacuum port in Settings before leaving No-Comm."
        )
    try:
        return VacuumBackendAdapter(cfg)
    except Exception as exc:
        if allow_simulation_fallback:
            return VacuumNoCommBackend(cfg)
        raise HardwareUnavailableError(
            f"Vacuum backend is unavailable in hardware mode: {exc}"
        ) from exc


def build_irm_arm_backend(
    cfg: IrmArmConfig,
    *,
    nocomm: bool = False,
    allow_simulation_fallback: bool = False,
) -> IrmArmBackend:
    """Build an IRM/ARM backend for the configured mode.

    Hardware mode fails closed: adapter construction failures raise
    :class:`HardwareUnavailableError` instead of returning a simulator.
    """
    if nocomm:
        return IrmArmNoCommBackend(cfg)
    try:
        return IrmArmBackendAdapter(cfg)
    except Exception as exc:
        if allow_simulation_fallback:
            return IrmArmNoCommBackend(cfg)
        raise HardwareUnavailableError(
            f"IRM/ARM backend is unavailable in hardware mode: {exc}"
        ) from exc


def build_af_demag_backend(
    cfg: AfDemagConfig,
    *,
    nocomm: bool = False,
    allow_simulation_fallback: bool = False,
) -> AfDemagBackend:
    """Build an AF demagnetizer backend for the configured mode.

    Hardware mode fails closed: adapter construction failures raise
    :class:`HardwareUnavailableError` instead of returning a simulator.
    """
    if nocomm:
        return AfDemagNoCommBackend(cfg)
    try:
        return AfDemagBackendAdapter(cfg)
    except Exception as exc:
        if allow_simulation_fallback:
            return AfDemagNoCommBackend(cfg)
        raise HardwareUnavailableError(
            f"AF demagnetizer backend is unavailable in hardware mode: {exc}"
        ) from exc


def build_squid_backend(
    cfg: SquidConfig,
    *,
    nocomm: bool = False,
    allow_simulation_fallback: bool = False,
) -> SquidBackend:
    """Build a SQUID backend for the configured mode.

    Hardware mode fails closed: adapter construction failures raise
    :class:`HardwareUnavailableError` instead of returning a simulator.
    """
    if nocomm:
        return SquidNoCommBackend(cfg)
    try:
        return SquidBackendAdapter(cfg)
    except Exception as exc:
        if allow_simulation_fallback:
            return SquidNoCommBackend(cfg)
        raise HardwareUnavailableError(
            f"SQUID backend is unavailable in hardware mode: {exc}"
        ) from exc


def build_susceptibility_backend(
    cfg: SusceptibilityConfig,
    *,
    nocomm: bool = False,
    allow_simulation_fallback: bool = False,
) -> SusceptibilityBackend:
    """Build an explicit bridge backend without silent live-mode simulation."""

    if nocomm:
        return SusceptibilityNoCommBackend(cfg)
    try:
        return SusceptibilityBackendAdapter(cfg)
    except Exception as exc:
        if allow_simulation_fallback:
            return SusceptibilityNoCommBackend(cfg)
        raise HardwareUnavailableError(
            f"Susceptibility bridge is unavailable in hardware mode: {exc}"
        ) from exc


def build_dcmotor_backend(
    *,
    port: str = "COM3",
    baud: int = 9600,
    nocomm: bool = False,
    allow_simulation_fallback: bool = False,
    config=None,
) -> DCMotorBackend:
    """Build a DC motor diagnostic backend.

    Hardware mode fails closed. ``allow_simulation_fallback`` is an explicit,
    caller-visible opt-in for training or offline development; the returned
    simulator is labelled and reports ``simulated`` as ``True``.
    """
    if nocomm:
        return DCMotorNoCommBackend(port=port, baud=baud)
    try:
        return DCMotorBackendAdapter(port=port, baud=baud, config=config)
    except Exception as exc:
        if allow_simulation_fallback:
            return DCMotorNoCommBackend(port=port, baud=baud)
        raise HardwareUnavailableError(
            f"DC motor backend is unavailable in hardware mode: {exc}"
        ) from exc

