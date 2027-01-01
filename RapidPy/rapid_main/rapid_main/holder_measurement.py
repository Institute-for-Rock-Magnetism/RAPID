"""Holder measurement command: acquire, validate, then install atomically.

VB6 ``Measure_Read`` measures the holder with a *blank* holder correction
(``blankHolder``), averages ``avgSteps`` validated blocks, and only then
replaces the module-level ``Holder``.  A rejected block halts the run and
leaves the previous holder active.

The default fits the accepted collection before replacement. The vb6_raw
option retains the original per-position average for comparisons.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
import math
from typing import Callable

from rapid_main.holder_model import DEFAULT_DRIFT_FACTOR, DEFAULT_SIGMA_FACTOR, DEFAULT_WARNING_FRACTION
from rapid_main.holder_state import (
    HolderCorrection,
    HolderStateError,
    HolderStateStore,
)
from rapid_main.magnetometer import (
    BracketedMeasurementBlock,
    BracketedMeasurementResult,
    DEFAULT_FLUX_RETRIES,
    FluxCountDiscontinuityError,
    ObservationIntegrityError,
    reduce_bracketed_measurement,
)
from rapid_main.squid_notes import repeat_text

AcquireBlock = Callable[[], BracketedMeasurementBlock]
RecoverHook = Callable[[object], object]


@dataclass(frozen=True)
class HolderMeasurementOutcome:
    """Result of one holder-measurement command."""

    installed: bool
    correction: HolderCorrection | None
    previous: HolderCorrection | None
    blocks: tuple[BracketedMeasurementBlock, ...] = ()
    results: tuple[BracketedMeasurementResult, ...] = ()
    recovery_attempts: int = 0
    rejection_reason: str = ""
    repeats: tuple[str, ...] = ()  # run-log text for each repeated block

    @property
    def kept_rejections(self) -> tuple[tuple[str, str], ...]:
        """Holder blocks kept after the last attempt although their baseline jumped."""
        return tuple(("SQUID", block.kept_after_rejection) for block in self.blocks if block.kept_after_rejection)

    @property
    def summary(self) -> str:
        if not (self.installed and self.correction):
            return self.rejection_reason
        return self.correction.summary + "".join(
            f"\nKept the last SQUID block although its baseline jumped: {reason}" for _, reason in self.kept_rejections)

    @property
    def retained_previous(self) -> bool:
        """True when the command finished without replacing the holder."""

        return not self.installed


class HolderMeasurementService:
    """Acquire, validate, and install a replacement holder correction."""

    def __init__(
        self,
        acquire: AcquireBlock,
        store: HolderStateStore,
        *,
        recover: RecoverHook | None = None,
        averaging_cycles: int = 1,
        flux_discontinuity_retries: int = DEFAULT_FLUX_RETRIES,
        clock: Callable[[], datetime] | None = None,
        holder_model: str = "moment",
        drift_factor: float = DEFAULT_DRIFT_FACTOR,
        sigma_factor: float = DEFAULT_SIGMA_FACTOR,
        warning_fraction: float = DEFAULT_WARNING_FRACTION,
    ) -> None:
        self._acquire = acquire
        self._store = store
        self._recover = recover
        self._averaging_cycles = max(1, int(averaging_cycles))
        self._retries = max(0, int(flux_discontinuity_retries))
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._fit_options = dict(holder_model=holder_model, drift_factor=drift_factor, sigma_factor=sigma_factor,
                                 warning_fraction=warning_fraction)

    @property
    def store(self) -> HolderStateStore:
        return self._store

    def measure(
        self,
        *,
        holder_id: str,
        hole: int = 0,
        susceptibility: object | None = None,
    ) -> HolderMeasurementOutcome:
        """Run the full holder command; never mutate state on any failure.

        ``susceptibility`` is an optional completed holder bridge acquisition
        (``SusceptibilityAcquisitionRecord``). VB6 measures it before the
        magnetic holder block; it is staged here and installed in the same
        atomic replacement, so a later magnetic failure discards it.
        """

        previous = self._store.current
        blocks: list[BracketedMeasurementBlock] = []
        results: list[BracketedMeasurementResult] = []
        recovery_attempts = 0
        repeats: list[str] = []

        for _cycle in range(self._averaging_cycles):
            attempt = 0
            while True:
                try:
                    block = self._acquire()
                    try:
                        result = reduce_bracketed_measurement(block)
                    except FluxCountDiscontinuityError as exc:
                        if not attempt or attempt < self._retries:
                            raise
                        # VB6 takes the last attempt for the holder too.
                        block = replace(block, kept_after_rejection=exc.validation.reason)
                        result = reduce_bracketed_measurement(block)
                except FluxCountDiscontinuityError as exc:
                    if attempt >= self._retries or self._recover is None:
                        return HolderMeasurementOutcome(
                            installed=False,
                            correction=None,
                            previous=previous,
                            blocks=tuple(blocks),
                            results=tuple(results),
                            recovery_attempts=recovery_attempts,
                            rejection_reason=(
                                f"Holder block rejected and not replaced: {exc}"
                            ),
                        )
                    attempt += 1
                    recovery_attempts += 1
                    repeats.append(repeat_text(exc.validation, attempt, self._retries + 1))
                    try:
                        self._recover(exc.validation)
                    except Exception as recovery_exc:  # recovery is hardware work
                        return HolderMeasurementOutcome(
                            installed=False,
                            correction=None,
                            previous=previous,
                            blocks=tuple(blocks),
                            results=tuple(results),
                            recovery_attempts=recovery_attempts,
                            rejection_reason=(
                                f"Holder recovery failed after a rejected block: {recovery_exc}"
                            ),
                        )
                    continue
                except (ObservationIntegrityError, ValueError, TimeoutError, OSError) as exc:
                    return HolderMeasurementOutcome(
                        installed=False,
                        correction=None,
                        previous=previous,
                        blocks=tuple(blocks),
                        results=tuple(results),
                        recovery_attempts=recovery_attempts,
                        rejection_reason=f"Holder acquisition failed: {exc}",
                    )
                blocks.append(block)
                results.append(result)
                break

        try:
            correction = HolderCorrection.from_collection(blocks, holder_id=holder_id,
                hole=hole, measured_at_iso=self._clock().isoformat(), **self._fit_options)
        except (HolderStateError, ValueError, TypeError, KeyError, OverflowError) as exc:
            return HolderMeasurementOutcome(installed=False, correction=None, previous=previous,
                blocks=tuple(blocks), results=tuple(results), recovery_attempts=recovery_attempts,
                rejection_reason=f'Holder collection was not accepted: {exc}')
        if susceptibility is not None:
            try:
                correction = _with_susceptibility(correction, susceptibility)
            except HolderStateError as exc:
                return HolderMeasurementOutcome(
                    installed=False,
                    correction=None,
                    previous=previous,
                    blocks=tuple(blocks),
                    results=tuple(results),
                    recovery_attempts=recovery_attempts,
                    rejection_reason=f"Holder susceptibility was not accepted: {exc}",
                )
        try:
            self._store.install(correction)
        except (HolderStateError, OSError) as exc:
            return HolderMeasurementOutcome(
                installed=False,
                correction=None,
                previous=previous,
                blocks=tuple(blocks),
                results=tuple(results),
                recovery_attempts=recovery_attempts,
                rejection_reason=f"Holder correction was not installed: {exc}",
            )
        return HolderMeasurementOutcome(
            installed=True,
            correction=correction,
            previous=previous,
            blocks=tuple(blocks),
            results=tuple(results),
            recovery_attempts=recovery_attempts,
            repeats=tuple(repeats),
        )


def _with_susceptibility(correction: HolderCorrection, record: object) -> HolderCorrection:
    """Attach a completed holder bridge acquisition to the staged correction."""

    if not bool(getattr(record, "is_holder", False)):
        raise HolderStateError("the susceptibility acquisition was not a holder measurement")
    if str(getattr(record, "outcome", "")) != "completed":
        raise HolderStateError("the holder susceptibility acquisition did not complete")
    if not bool(getattr(record, "safe_state_confirmed", False)):
        raise HolderStateError("the lift safe state was not confirmed after the bridge read")
    value = getattr(record, "bridge_scaled_value", None)
    if value is None or not math.isfinite(float(value)):
        raise HolderStateError("the holder bridge value is missing or non-finite")
    evidence_id = str(getattr(record, "acquisition_id", "")).strip()
    measured_at = str(getattr(record, "completed_iso", "")).strip()
    if not evidence_id or not measured_at:
        raise HolderStateError("the holder bridge value has no evidence identity or timestamp")
    if bool(getattr(record, "simulated", False)) != bool(correction.simulated):
        raise HolderStateError(
            "the holder bridge and magnetic holder blocks disagree about simulation state"
        )
    return replace(
        correction,
        susceptibility_raw=float(value),
        susceptibility_measured_at_iso=measured_at,
        susceptibility_evidence_id=evidence_id,
    )
