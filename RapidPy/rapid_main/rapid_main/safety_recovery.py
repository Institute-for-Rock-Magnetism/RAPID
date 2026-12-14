"""Route the station's safety record to RAPID's existing recovery controls."""

from rapidpy_common.hardware_safety import HardwareSafetyError, live_owner_message, require_recoverable
from rapidpy_common.startup_closeout import APPS, describe_pending, owner_of


_CONTROLS = {
    "Treatment Recovery": "IRM / ARM Control and select Zero Field",
    "Recover Interrupted Queue": "Diagnostics > Recover Interrupted Queue",
    "Clean Coils": "Diagnostics > Clean Coils and select Verify Clean Coils Outputs Off",
    "DC Motors": "Diagnostics > DC Motors and select Recover: Verify Stopped",
    "Vacuum": "Diagnostics > Vacuum and select Release / Verify Off",
    "Transverse Probe Scan": "Diagnostics > Transverse Probe Scan and select Verify Safe State",
    "Automated Calibration": "Automated Calibration and select Verify safe state",
}


def pending_recovery_message(*, state=None, store=None):
    """Describe the recorded owner, including which RAPID control to use."""
    if state is None:
        status = describe_pending("rapid_main", store)
        if status.kind == "live" or status.state is None or status.owner.app_id is None:
            if status.kind == "none":
                return "Hardware safe state is unverified. Check the instrument before continuing."
            return status.message
        state = status.state
    message = live_owner_message(state)
    if message:
        return message
    owner = owner_of(state)
    if owner.app_id is None:
        if owner.candidates:
            names = " or ".join(APPS[candidate][0] for candidate in owner.candidates)
            return f"The unfinished operation could belong to {names}. Check which app started it."
        if state.get("family") == "af_diagnostic":
            return ("An unfinished ADwin helper diagnostic must be recovered in the helper app "
                    "that started it, using its original board settings.")
        return "Check which app started the unfinished operation before trying recovery."
    if owner.app_id == "rapid_main":
        control = _CONTROLS.get(owner.panel, owner.panel)
        if state is not None and state.get("profile", {}).get("helper") == "rapid_main_mcc_vacuum_off":
            control = "Diagnostics > Vacuum and select Release / all vacuum outputs OFF"
        return f"RAPID has an unfinished operation. Open {control}."
    return (f"{APPS[owner.app_id][0]} has an unfinished operation. "
            f"Open {APPS[owner.app_id][0]} and use {owner.panel}.")


def recover_startup_outputs(state, *, hardware_mode, af, motors, store):
    """Use only existing, non-replaying verification on connected backends."""
    require_recoverable(state)
    owner = owner_of(state)
    helper = state["profile"].get("helper")
    if hardware_mode and owner.app_id == "rapid_main":
        if state["family"] == "af_diagnostic" and helper == "rapid_main_clean_coils":
            from .af_clean_coils import CleanCoilsService
            from .diagnostic_services import AfDemagBackendAdapter

            if isinstance(af, AfDemagBackendAdapter) and af.is_connected():
                CleanCoilsService(af, store=store).recover(
                    cancelled=lambda: False, progress=lambda _: None, expected=state)
                return
        if state["family"] == "motion_diagnostic" and helper == "rapid_main_dc_motors":
            from .diagnostic_services import DCMotorBackendAdapter

            if isinstance(motors, DCMotorBackendAdapter) and motors.is_connected():
                motors.recover_stop(expected=state)
                return
    raise HardwareSafetyError(pending_recovery_message(state=state, store=store))
