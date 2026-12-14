"""Owner-checked recovery and Qt lifecycle wiring for the two AF diagnostics."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import os
import sys
from tempfile import NamedTemporaryFile
from types import SimpleNamespace

from PySide6 import QtWidgets

from rapidpy_common import af_diagnostic_safety
from rapidpy_common.adwin_af import AdwinBoardConfig, AdwinCoilLimits, default_sineout_process_file
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore, default_safety_path
from rapidpy_common.paths import station_data_directory
from rapidpy_common.safety_ui import CloseoutGuard, LifecycleRunner, SafetyBanner
from rapidpy_common.startup_closeout import CloseoutResult, SafeStateResult, SafetyLifecycle, describe_pending, owner_of


_SETTINGS_CHANGED = (
    "Station settings changed since the unfinished operation; restore them in Settings Editor."
)
_BOARD_UNAVAILABLE = "ADwin does not answer. Recover now after it is powered and connected."


def _board_timed_out(exc):
    message = str(exc).lower()
    return (message.startswith(("af diagnostic recovery failed:", "af diagnostic output recovery failed:"))
            and any(reason in message for reason in ("adwin error 2:", "adwin error 2.", "timeout", "timed out")))


def stable_backend(backend):
    """Materialize explicitly selected bundle files before saving or binding them."""
    bundle = getattr(sys, "_MEIPASS", None)
    if not bundle:
        return backend
    bundle = Path(bundle).resolve()

    def relative_to_bundle(path):
        try:
            return path.resolve().relative_to(bundle)
        except ValueError:
            return None

    def installed_path(relative):
        if relative == Path("VB6/ADwin/sineout.T91"):
            return station_data_directory("adwin") / relative.name
        return station_data_directory("adwin", "bundled", *relative.parts[:-1]) / relative.name

    bin_folder = Path(backend.bin_folder).expanduser() if backend.bin_folder else None
    stable = {}
    for field in ("boot_file", "process_file"):
        name = getattr(backend, field)
        if not name:
            continue
        source = Path(name).expanduser()
        if bin_folder is not None:
            source = bin_folder / source
        relative = relative_to_bundle(source)
        if relative is None or (not Path(name).is_absolute() and bin_folder is None and not source.is_file()):
            continue
        target = installed_path(relative)
        if source.is_file():
            data = source.read_bytes()
            if not target.is_file() or target.read_bytes() != data:
                with NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
                    temporary_path = Path(temporary.name)
                    try:
                        temporary.write(data)
                        temporary.close()
                        os.replace(temporary_path, target)
                    finally:
                        temporary_path.unlink(missing_ok=True)
        stable[field] = str(target)
    if bin_folder is not None:
        relative = relative_to_bundle(bin_folder)
        if relative is not None:
            stable["bin_folder"] = str(station_data_directory("adwin", "bundled", *relative.parts))
    return replace(backend, **stable) if stable else backend


def ramp_board(backend):
    """Board settings on stable paths, with relay wiring from the station file."""
    if not backend.process_file:
        backend = replace(backend, process_file=default_sineout_process_file())
    backend = stable_backend(backend)
    return AdwinBoardConfig.for_station(
        legacy=backend.legacy_relay_settings, board_num=backend.board_num,
        bin_folder=backend.bin_folder, boot_file=backend.boot_file, process_file=backend.process_file,
        ramp_dac_chan=backend.ramp_dac_chan, monitor_adc_chan=backend.monitor_adc_chan,
    )


def coil_limits(config):
    return AdwinCoilLimits(config.axial_max_ramp, config.axial_max_monitor,
                          config.trans_max_ramp, config.trans_max_monitor)


class _OwnedRecoveryStore(HardwareSafetyStore):
    """Recheck the record inside the lease acquired by the AF family wrapper."""

    def __init__(self, path, app_id, expected, profile):
        super().__init__(path)
        self.app_id = app_id
        self.expected = expected
        self.profile = profile

    @contextmanager
    def operation_lease(self):
        with super().operation_lease():
            state = self.pending()
            if (state is None or state["token"] != self.expected["token"]
                    or state["family"] != "af_diagnostic" or owner_of(state).app_id != self.app_id):
                raise HardwareSafetyError("The unfinished operation changed. Check which app needs to recover it.")
            try:
                self.pending(self.profile)
            except HardwareSafetyError as exc:
                if str(exc).startswith("Station wiring/calibration changed"):
                    raise HardwareSafetyError(_SETTINGS_CHANGED) from exc
                raise
            yield


class _AfLifecycle(SafetyLifecycle):
    def __init__(self, safety):
        self.safety = safety
        super().__init__(safety.app_id, store=safety.store, recover_own=safety._recover_own,
                         stop_workers=safety._stop_workers)

    def closeout(self, *, workers_stopped=False):
        safety = self.safety
        safety.recovered_board = None
        result = super().closeout(workers_stopped=workers_stopped)
        if not result.can_close or not safety.controllers:
            return result
        if describe_pending(safety.app_id, safety.store).kind != "none":
            return result  # A different app owns the station.
        for number, controller in safety.controllers.items():
            if number == safety.recovered_board:
                continue
            if controller.board.board_num != number:
                return CloseoutResult(False, False, "Outputs NOT verified off. ADwin binding changed.")
            plan = {"action": "verify_outputs_off", "owner_app": safety.app_id}
            with af_diagnostic_safety.af_diagnostic_operation(controller, plan, store=safety.store):
                pass  # The journal's finally block performs non-booting recovery.
        return CloseoutResult(True, False, "Outputs verified off.")


class _AfCloseoutGuard(CloseoutGuard):
    @property
    def closing(self):
        return self._closing

    def handle_close(self, event):
        if not self._confirmed:
            self._window.centralWidget().setEnabled(False)
        super().handle_close(event)

    def _closeout_finished(self, result):
        if not isinstance(result, Exception) and not result.waiting:
            self._log(result.message)
        super()._closeout_finished(result)
        if not self.closing:
            self._window.centralWidget().setEnabled(True)
            self._window._safety.startup()


class AfSafety:
    def __init__(self, window, app_id, *, saved_board, saved_limits, controller, stop_workers):
        self.window = window
        self.app_id = app_id
        self.store = HardwareSafetyStore(default_safety_path())
        self.saved_board = saved_board
        self.saved_limits = saved_limits
        self.controller = controller
        self.stop_workers = stop_workers
        self.started = False
        self.running = False
        self._unresponsive_token = None
        self._boot_token = None
        self._after_check = None
        self._offer_boot = False
        self.banner = SafetyBanner()
        self.banner.label.setWordWrap(True)
        self.banner.recover_requested.connect(self.recover_now)
        self.runner = LifecycleRunner(window)
        self.runner.finished.connect(self._finished)
        self.controllers = {}
        self.lifecycle = _AfLifecycle(self)
        self.closeout = _AfCloseoutGuard(window, self.lifecycle, banner=self.banner, log=window._append)

    @property
    def busy(self):
        return not self.started or self.running or self.closeout.closing or self.window._close_after_cleanup

    def startup(self):
        if not self.started and not self.closeout.closing:
            self.started = True
            self._start(self.lifecycle.startup)

    def prepare_output(self, launch):
        if not self.busy and self.window._worker_thread is None:
            self._start(self.lifecycle.prepare_output, launch)

    def test_relay(self):
        def run():
            self.window._apply_relays()
            self.report_worker_cleanup()

        self.prepare_output(run)

    def recover_now(self):
        if not self.busy and self.window._worker_thread is None:
            self._start(self._recover_explicit, offer_boot=True)

    def report_worker_cleanup(self):
        controller = getattr(self.window._worker, "session_controller", None)
        if controller is not None:
            self.remember(controller)
        status = describe_pending(self.app_id, self.store)
        self.banner.show_status(status)
        if status.kind != "none":
            self.window._append(status.message)

    def _stop_workers(self):
        return self.stop_workers() and not self.running

    def remember(self, controller):
        self.controllers[controller.board.board_num] = controller

    def _start(self, method, after_check=None, *, offer_boot=False):
        self.running = True
        self._after_check = after_check
        self._offer_boot = offer_boot
        self.window.centralWidget().setEnabled(False)
        self.window._append("Checking AF output safety…")
        self.runner.start(method)

    def _finished(self, result):
        self.running = False
        launch, self._after_check = self._after_check, None
        if isinstance(result, Exception):
            result = SafeStateResult(False, "error", f"Outputs NOT verified off. {result}")
        self.window.centralWidget().setEnabled(not self.closeout.closing and result.kind != "live")
        self.banner.show_status(result)
        if result.ok and result.message == "Outputs verified off.":
            self.window._set_relay_status("Relays verified off.", "#0f766e")
        if launch is None or not result.ok:
            self.window._append(result.message)
        if self.closeout.closing:
            return
        if result.ok and launch is not None:
            launch()
        elif (self._offer_boot and self._unresponsive_token and result.message.endswith(_BOARD_UNAVAILABLE)
              and callable(getattr(af_diagnostic_safety, "recover_af_diagnostic_by_boot", None))):
            token = self._unresponsive_token
            buttons = QtWidgets.QMessageBox.StandardButton
            answer = QtWidgets.QMessageBox.question(
                self.window, "ADwin recovery", "Boot the saved ADwin board to verify that its outputs are off?",
                buttons.Yes | buttons.Cancel, buttons.Cancel,
            )
            if answer == buttons.Yes and not self.busy:
                self._start(lambda: self._recover_by_boot(token))

    def _recover_by_boot(self, token):
        self._boot_token = token
        try:
            return self.lifecycle.recover_now()
        finally:
            self._boot_token = None

    def _recover_explicit(self):
        self._unresponsive_token = None
        result = self.lifecycle.recover_now()
        if not result.ok or result.message == "Outputs verified off.":
            return result
        # This control also verifies idle outputs on request. Journal the
        # check so a failure can be recovered and a new owner blocks writes.
        controller = self.controller(board=self.saved_board(), limits=self.saved_limits())
        operation = {"action": "verify_outputs_off", "owner_app": self.app_id}
        try:
            with af_diagnostic_safety.af_diagnostic_operation(controller, operation, store=self.store):
                self.remember(controller)
        except HardwareSafetyError as exc:
            status = describe_pending(self.app_id, self.store)
            if status.kind == "own":
                reason = _BOARD_UNAVAILABLE if _board_timed_out(exc) else str(exc)
                return SafeStateResult(False, "own", f"Outputs NOT verified off. {reason}", can_recover=True)
            if status.kind != "none":
                return SafeStateResult(False, status.kind, status.message)
            if str(exc).startswith("Another process is updating"):
                return SafeStateResult(False, "busy", "Another app is using the instrument. Wait and try again.")
            raise
        return SafeStateResult(True, "none", "Outputs verified off.")

    def _recover_own(self, state):
        if state["family"] != "af_diagnostic" or owner_of(state).app_id != self.app_id:
            raise HardwareSafetyError("Use the app that started the unfinished operation to recover it.")
        if self._boot_token is not None and self._boot_token != state["token"]:
            raise HardwareSafetyError("The unfinished operation changed. Select Recover now to check it.")
        board, limits = self.saved_board(), self.saved_limits()
        profile = af_diagnostic_safety.station_profile(SimpleNamespace(board=board, limits=limits))
        if state["profile"] != profile:
            raise HardwareSafetyError(_SETTINGS_CHANGED)
        store = _OwnedRecoveryStore(self.store.path, self.app_id, state, profile)
        if self.closeout.closing:
            controller = self.controllers.get(board.board_num)
            if controller is None:
                raise HardwareSafetyError("No session connection. Use Recover now before closing.")
            if af_diagnostic_safety.station_profile(controller) != profile:
                raise HardwareSafetyError(_SETTINGS_CHANGED)
        else:
            controller = self.controller(board=board, limits=limits)
            self.remember(controller)
        recover = af_diagnostic_safety.recover_af_diagnostic
        if self._boot_token is not None:
            recover = getattr(af_diagnostic_safety, "recover_af_diagnostic_by_boot", recover)
        try:
            recover(controller, store=store)
            self.recovered_board = board.board_num
        except HardwareSafetyError as exc:
            if _board_timed_out(exc):
                self._unresponsive_token = state["token"]
                raise HardwareSafetyError(_BOARD_UNAVAILABLE) from exc
            raise
