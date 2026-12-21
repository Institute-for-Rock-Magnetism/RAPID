"""Original-station field cutoff evidence before queue transfer and release."""
import copy
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
import uuid

from rapidpy_common.adwin_af import AdwinAFController
from rapidpy_common.mcc_daq import MccDaq
from rapidpy_common.hardware_safety import HardwareSafetyError
from rapidpy_common.relay_wiring import require_confirmed_wiring
from .arm_bias import ArmBiasBackend
from .pulse_circuit import PulseCircuit, PulseCircuitError, validate_pulse_bindings
from .queue_compiler import is_nrm_label
from .thermal import preheated_label


def _snapshot(value):
    return json.loads(json.dumps(value, allow_nan=False))


NRM_REASON = 'NRM-only, pulse IRM disabled'


def require_disabled_pulse(config, wiring):
    require_confirmed_wiring(wiring)
    if (config.axial_enabled is not False or config.transverse_enabled is not False
            or type(config.relay_board) is not int or config.relay_board != -1 or wiring.irm_mask):
        raise HardwareSafetyError('Original participating pulse cutoff circuitry is required before startup.')


def require_nrm_plan(plan):
    if (plan.get('kind') == 'tray_rod_calibration' and isinstance(plan.get('calibration_plan'), dict)
            and not plan.get('commands') and not plan.get('samples')):
        return  # A tray scan only lifts and reads. No step in it can apply a field.

    def nrm(row):
        labels = row.get('measurement_labels')
        if not isinstance(labels, (list, tuple)) or not labels or any(not isinstance(label, str) for label in labels):
            return False
        try:
            # A sample heated outside RAPID is only measured, so no step needs the field circuits.
            measured = labels[1:] if preheated_label(labels) is not None else labels
        except ValueError:
            return False
        return all(map(is_nrm_label, measured))

    commands = plan.get('commands', [])
    found = False
    for command in commands:
        kind = command.get('command_type')
        if kind == 'Meas' and nrm(command):
            found = True
        elif kind not in ('Holder', 'Goto', 'Flip', 'InitUp') or command.get('measurement_labels'):
            raise HardwareSafetyError('Only an NRM queue may run without native pulse cutoff.')
    if not found or any(not isinstance(row, dict) or not nrm(row) for row in plan.get('samples', [])):
        raise HardwareSafetyError('Explicit NRM measurements are required without native pulse cutoff.')


def verify_pulse_confirmation(root, confirmation):
    startup = root['plan']['startup']
    require_nrm_plan(root['plan']['commands'])
    if (not confirmation or startup.get('pulse_irm_confirmation') != confirmation
            or confirmation['reason'] != NRM_REASON or confirmation['supply_off_or_disconnected'] is not True
            or confirmation['queue_run_id'] != root['run_id'] or confirmation['operator'] != startup['operator']
            or not confirmation['config_hash'] or not confirmation['timestamp_iso']):
        raise HardwareSafetyError('Restore the original operator confirmation for this NRM queue.')


@dataclass(frozen=True)
class QueueFieldOutputsRecord:
    operation: dict
    station_profile: dict
    arm: dict | None
    pulse: dict | None
    af: dict | None
    errors: tuple
    safe_state_confirmed: bool
    field_context: dict
    simulated: bool = False
    record_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp_iso: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    schema: str = 'rapidpy.queue_field_outputs.v1'

    def to_dict(self):
        return asdict(self)


class QueueFieldOffProof(dict):
    def __init__(self, owner, context):
        super().__init__(_snapshot(context))
        self.owner = owner


def field_outputs_proof(session, value):
    if value is True:
        return None  # Existing explicit operator-attestation callers.
    if not isinstance(value, QueueFieldOffProof) or value.owner.require(session) != value:
        raise HardwareSafetyError('Verify original participating field outputs off before transfer or release.')
    return _snapshot(dict(value))


class QueueFieldOutputs:
    """Off-only: no boot, charge, fire, specimen motion or vacuum release."""
    def __init__(self, af, pulse, arm, *, confirmation=None, pulse_config=None):
        if (not isinstance(af, AdwinAFController)
                or not isinstance(arm, ArmBiasBackend) or not isinstance(arm.controller, MccDaq)):
            raise HardwareSafetyError('Queue field cutoff requires native AF and ARM circuits.')
        if pulse is None and confirmation and pulse_config is not None:
            require_disabled_pulse(pulse_config, af.board.relay_wiring())
        elif (confirmation is not None or not isinstance(pulse, PulseCircuit)
                or not isinstance(pulse.daq, MccDaq) or not isinstance(pulse.relays, AdwinAFController)):
            raise HardwareSafetyError('Queue field cutoff requires native AF, pulse and ARM circuits.')
        self.confirmation, self.pulse_config = copy.deepcopy(confirmation), pulse_config
        self.af, self.pulse, self.arm = af, pulse, arm
        self.instance_id = uuid.uuid4().hex
        self.profile = self._profile()
        self._validate_circuits()
        self.last_record = None

    def _profile(self):
        return _snapshot(dict(helper='rapid_main_queue_field_outputs',
            af=dict(board=self.af.board.profile(), limits=asdict(self.af.limits)),
            pulse=(dict(configuration=asdict(self.pulse.cfg), relay_board=self.pulse.relays.board.profile())
                   if self.pulse is not None else dict(configuration=asdict(self.pulse_config),
                                                       confirmation=self.confirmation)),
            arm=asdict(self.arm.cfg)))

    def handles(self):
        pulse = (self.pulse.daq, self.pulse.relays) if self.pulse is not None else ()
        return self.af, *pulse, self.arm.controller

    def matches_pulse(self, backend):
        if self.pulse is None:
            return backend is None
        return (getattr(backend, 'daq', None) is self.pulse.daq
                and getattr(backend, 'relays', None) is self.pulse.relays)

    def _validate_circuits(self):
        arm = self.arm.cfg
        if (self.arm.controller.board != arm.arm_board
                or any(getattr(device, 'simulated', False) is True for device in
                       (*self.handles(), self.pulse, self.arm))):
            raise HardwareSafetyError('Field cutoff circuit boards differ from the original physical station.')
        if self.pulse is None:
            require_disabled_pulse(self.pulse_config, self.af.board.relay_wiring())
            cfg = self.pulse_config
        else:
            cfg = self.pulse.cfg
            validate_pulse_bindings(cfg, require_irm=False)
            if self.pulse.daq.board != cfg.board or self.pulse.relays.board.board_num != cfg.relay_board:
                raise HardwareSafetyError('Field cutoff circuit boards differ from the original physical station.')
        if cfg.board == arm.arm_board and (cfg.dac_channel == arm.arm_dac_channel
                or (cfg.digital_port == arm.arm_digital_port and arm.arm_gate_bit in {cfg.fire_bit, cfg.trim_bit})):
            raise HardwareSafetyError('ARM and pulse output bindings must not alias on the same MCC board.')

    def _validate(self, session):
        session.child_store._owned()
        root = session.store._queue(session.token)
        if (root['profile'].get('helper') != 'rapid_main_queue'
                or root['profile']['stage_profiles'].get('field_outputs') != self.profile
                or self._profile() != self.profile):
            raise HardwareSafetyError('Restore the original queue field circuit calibration and binding before I/O.')
        self._validate_circuits()
        if self.pulse is None:
            verify_pulse_confirmation(root, self.confirmation)
        return root

    def require(self, session):
        self._validate(session)
        context = session.store.latest_field_context(session.token)
        if (not isinstance(context, dict) or context.get('schema') != 'rapidpy.queue_field_off_state.v1'
                or context.get('queue_token') != session.token or context.get('instance_id') != self.instance_id
                or context.get('phase') != 'off'):
            raise HardwareSafetyError('Verify participating outputs off on the original live queue circuits.')
        return QueueFieldOffProof(self, context)

    def verify_off(self, session, *, recovery=False, recovery_operator=None):
        root = self._validate(session)
        child, operation = session.child_store, dict(action='verify_participating_field_outputs_off', recovery=recovery)
        if recovery_operator is not None:
            if (recovery is not True or session.is_recovery is not True
                    or not isinstance(recovery_operator, str) or not recovery_operator.strip()):
                raise HardwareSafetyError('Record a named operator for restart field recovery.')
            operation['recovery_operator'] = recovery_operator.strip()
        stage = root['stage']
        if stage and stage['status'] == 'pending':
            if (recovery is not True or session.is_recovery is not True or stage['family'] != 'field_outputs'
                    or stage['profile'] != self.profile):
                raise HardwareSafetyError('Recover the original unfinished stage before field-output verification.')
            token = stage['token']
        else:
            token = child.begin('field_outputs', operation, self.profile, run_id=root['run_id'])
        record = self._perform_cutoff(session, operation, root['run_id'])
        child.finish(token, self.profile, record)
        if not record.safe_state_confirmed:
            raise HardwareSafetyError('Queue field cutoff remains pending: ' + '; '.join(record.errors))
        return self.require(session)

    def cutoff_for_containment(self, session, intent):
        root = self._validate(session)
        stage = root['stage']
        scope = 'restart' if session.is_recovery else 'live'
        if (scope != intent.scope or (scope == 'live' and intent.shutdown_attestation is None)
                or not stage or stage['status'] != 'pending'
                or stage['record'] != _snapshot(intent.to_dict()) or intent.status != 'started'):
            raise HardwareSafetyError('The original persisted containment intent is required.')
        operation = dict(action=f'{scope}_containment_cutoff', queue_stage_token=stage['token'],
                         attempt_id=intent.record_id, operator=intent.operator)
        return self._perform_cutoff(session, operation, root['run_id'])

    def _perform_cutoff(self, session, operation, run_id):
        errors, arm_record, pulse_record, af_record = cutoff_fields(
            self.af, self.arm, self.pulse, run_id=run_id, sample_id='queue-field-cutoff',
            verify_isolation=lambda: self._validate(session))
        try:
            self._validate(session)
        except Exception as exc:
            errors.append(str(exc))
        safe = not errors and arm_record is not None and af_record is not None
        context = dict(schema='rapidpy.queue_field_off_state.v1', queue_token=session.token,
            instance_id=self.instance_id, evidence_id=uuid.uuid4().hex, phase='off' if safe else 'unverified')
        record = QueueFieldOutputsRecord(operation, copy.deepcopy(self.profile), arm_record, pulse_record,
                                          af_record, tuple(errors), safe, context)
        self.last_record = record
        return record


def cutoff_fields(af, arm, pulse, *, run_id, sample_id, verify_isolation, arm_required=True):
    """Off-only sequence shared by queue evidence and the original live session."""
    errors, arm_record, pulse_record, af_record = [], None, None, None
    bias_zero = arm is None and not arm_required
    if arm is None and arm_required:
        errors.append('ARM cutoff unavailable. Bias zero is unverified.')
    if arm is not None:
        try:
            arm_record = arm.clear_bias_verified().to_dict()
            bias_zero = arm.bias_zero_confirmed is True
            if arm_record['safe_state_confirmed'] is not True:
                errors.append('ARM cutoff: ' + arm_record['error'])
        except Exception as exc:
            errors.append('ARM cutoff: ' + str(exc))

    # The independent ARM gate can open after its own DAC settles. The shared
    # relay word must wait for both AF DACs and the capacitor as well.
    af_zero = False
    if af is not None:
        try:
            af.recover_safe_field(clear_relays=False)
            af_record = copy.deepcopy(af.last_safe_field_recovery)
            af_zero = af_record['outputs_zero_confirmed'] is True
        except Exception as exc:
            af_record = copy.deepcopy(getattr(af, 'last_safe_field_recovery', None))
            errors.append('AF cutoff: ' + str(exc))
    initial_af_record = copy.deepcopy(af_record)
    pulse_safe = False
    if pulse is None:
        verify_isolation()
        pulse_safe = True
    else:
        try:
            pulse_record = pulse.recover_safe_state(sample_id=sample_id, run_id=run_id,
                clear_relays=af_zero and bias_zero).to_dict()
            pulse_safe = pulse_record['safe_state_confirmed'] is True and pulse_record['simulated'] is False
        except PulseCircuitError as exc:
            pulse_record = exc.record.to_dict()
            errors.append('Pulse discharge: ' + str(exc))
        except Exception as exc:
            errors.append('Pulse discharge: ' + str(exc))
    if af_zero and bias_zero and pulse_safe:
        try:
            af.recover_safe_field(clear_relays=True)
            af_record = copy.deepcopy(af.last_safe_field_recovery)
            if af_record['safe_state_confirmed'] is not True:
                errors.append('AF relay clear was not verified.')
        except Exception as exc:
            af_record = copy.deepcopy(getattr(af, 'last_safe_field_recovery', None))
            errors.append('AF cutoff: ' + str(exc))
    elif af is not None or pulse is not None:
        errors.append('AF relay cutoff withheld until DAC zero and pulse discharge are verified.')
    if af_record is not None:
        af_record['initial_output_cutoff'] = initial_af_record
    return errors, arm_record, pulse_record, af_record


class SessionFieldOutputs:
    """Keep the probed circuits even if an adapter subsequently loses its connection."""

    def __init__(self, backend):
        self.store = backend._safety_store
        self.boards = {}
        self.remember(backend._af_demag)
        self.arm = backend._arm_bias
        self.pulse = backend._pulse_irm.make_circuit() if backend._pulse_irm is not None else None
        self.config = backend._config
        self.bindings = self._bindings()

    def remember(self, adapter):
        controller = getattr(adapter, '_controller', None)
        if isinstance(controller, AdwinAFController):
            self.boards.setdefault(controller.board.board_num, controller)

    def __bool__(self):
        return bool(self.boards or self.arm is not None or self.pulse is not None)

    def _bindings(self):
        cfg = self.config
        return copy.deepcopy((cfg.irm_arm, cfg.pulse_irm, cfg.vacuum.mcc_outputs, cfg.af_demag.cooler_output))

    def _validate(self):
        arm, pulse, vacuum, cooler = self.bindings
        if (self._bindings() != self.bindings
                or any(key != ctrl.board.board_num for key, ctrl in self.boards.items())):
            raise HardwareSafetyError('Field bindings changed. Restore the original station before cutoff.')
        reserved = {tuple(value) for value in vacuum.values()}
        reserved.add(tuple(cooler))
        if self.arm is not None:
            gate = (arm.arm_board, arm.arm_digital_port, arm.arm_gate_bit)
            if (gate in reserved or self.arm.cfg != arm or self.arm.controller.board != arm.arm_board):
                raise HardwareSafetyError('ARM cutoff requires the original independent gate and DAC.')
            reserved.add(gate)
        if self.pulse is not None:
            validate_pulse_bindings(pulse, require_irm=False)
            if (self.pulse.cfg != pulse or self.pulse.daq.board != pulse.board
                    or self.boards.get(pulse.relay_board) is not self.pulse.relays
                    or any((pulse.board, pulse.digital_port, bit) in reserved for bit in (pulse.fire_bit, pulse.trim_bit))
                    or (self.arm is not None and arm.arm_board == pulse.board and arm.arm_dac_channel == pulse.dac_channel)):
                raise HardwareSafetyError('Pulse cutoff requires the original independent outputs.')

    def _no_pulse(self):
        cfg = self.config.pulse_irm
        if self.boards and (cfg.axial_enabled or cfg.transverse_enabled or cfg.relay_board != -1):
            raise HardwareSafetyError('Pulse discharge unavailable. Relay clear withheld.')

    def verify_off(self, *, treatment=None, profile=None):
        if not self:
            return
        with self.store.operation_lease():
            pending = self.store.pending()
            if treatment is not None:
                from rapidpy_common.startup_closeout import owner_of
                # Off-only retry on the original treatment. No motor recovery,
                # journal settlement or bypass of the operator warning.
                if (pending != treatment or pending['family'] not in {'pulse', 'af', 'arm', 'rrm'}
                        or owner_of(pending).app_id != 'rapid_main' or profile is None
                        or self.store.pending(profile) != pending):
                    raise HardwareSafetyError('The original treatment or station binding has changed.')
            elif pending is not None:
                raise HardwareSafetyError('Recover the original unfinished operation before field cutoff.')
            self._validate()
            boards = dict(self.boards)
            first = self.pulse.cfg.relay_board if self.pulse is not None else next(iter(boards), None)
            errors, _, _, _ = cutoff_fields(boards.pop(first, None), self.arm, self.pulse,
                sample_id='session-field-cutoff', run_id='', verify_isolation=self._no_pulse,
                arm_required=self.config.irm_arm.arm_enabled)
            # The IRM diagnostic may have probed a second ADwin device number.
            for controller in boards.values():
                try:
                    controller.recover_safe_field(clear_relays=not errors)
                except Exception as exc:
                    errors.append(f'ADwin cutoff: {exc}')
            if errors:
                raise HardwareSafetyError('; '.join(errors))
