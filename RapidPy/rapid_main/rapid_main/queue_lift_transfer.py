"""Native pickup, height reference and supported dropoff under a queue claim."""
import copy
from dataclasses import asdict, dataclass, replace
import math
import json
import time

from .twin.model import ChangerReading, ValueKind, WorkflowReading
from .twin.producers import emit, pin_epoch

from rapidpy_common.hardware import MoveResult, sample_dropoff_position
from rapidpy_common.hardware_safety import HardwareSafetyError
from rapidpy_common.motor_diagnostic_safety import verify_stopped_in_place
from .queue_station import _integer
from .queue_table_motion import QueueTableMoveRecord

# The lift lands within 150 counts (1.6 mm), so a shorter "specimen" is an empty cup.
MIN_SPECIMEN_COUNTS = 150
# A holding servo drifts a few counts between pickup and grip. 50 counts is 0.5 mm.
LIFT_HOLD_COUNTS = 50
# A returned sample may settle a little higher than it was picked up. 200 counts is 2.1 mm.
DROPOFF_HIGH_COUNTS = 200


def _require_specimen(height, slot, minimum=MIN_SPECIMEN_COUNTS):
    if height < minimum:
        raise HardwareSafetyError(f'No specimen was found in cup {slot}. The tube stopped {height} counts above the set '
                                  f'cup bottom, and a specimen stands at least {minimum} counts high.')


@dataclass(frozen=True)
class QueueSpecimenState:
    queue_token: str
    sample_id: str
    original_slot: int
    phase: str
    pickup_position_raw: int | None = None
    sample_height: int | None = None
    file_id: str = ''
    schema: str = 'rapidpy.queue_specimen_state.v1'

    def to_dict(self):
        return asdict(self)

    @classmethod
    def read(cls, value, session, geometry):
        try:
            state = cls(**value)
            if (state.schema != 'rapidpy.queue_specimen_state.v1' or state.queue_token != session.token
                    or not isinstance(state.sample_id, str) or not state.sample_id.strip()
                    or not isinstance(state.file_id, str)
                    or state.phase not in {'picked', 'lifted', 'supported', 'clear', 'unverified'}):
                raise ValueError('invalid specimen identity or phase')
            geometry.specimen_slot(state.original_slot)
            if type(state.original_slot) is not int:
                raise ValueError('invalid original slot type')
            for item in (state.pickup_position_raw, state.sample_height):
                if item is not None and (type(item) is not int or not -(2**31) <= item < 2**31):
                    raise ValueError('invalid specimen count')
            if state.phase in {'lifted', 'supported', 'clear'} and (state.sample_height is None or state.sample_height <= 0):
                raise ValueError('missing referenced sample height')
            if state.phase == 'picked' and state.pickup_position_raw is None:
                raise ValueError('missing pickup position')
            return state
        except (TypeError, ValueError) as exc:
            raise HardwareSafetyError('Original specimen transfer context is invalid: ' + str(exc)) from exc


@dataclass(frozen=True)
class GentlePickup:
    """Feel for a thin specimen instead of driving into it.

    The standard pickup drives at the cup bottom at full lift speed until something stops it.
    On a hard chip about 2 mm thick that blow can shift the chip or the lift's count.
    """
    slow_from: int            # counts where the slow descent begins
    counts_per_cm: float


GRIP_SETTLE_S = .3            # VB6 Changer_ProcessSample waits this long after the valve opens
REST_MAX_AGE_S = 3.           # how long a check that every motor is stopped can stand in for the other axes


def settled_pickup(motor, axis, *, sleep, monotonic):
    """MotorSerialClient.sample_pickup, waiting for a steady reading instead of a fixed second.

    VB6 pauses 1 s so the rod can settle before its position becomes the specimen height.
    Here the pause ends once the lift has stayed within 2 counts for 0.2 s, and never exceeds 1 s.
    """
    config = motor.config
    motor._check_motion_cancel()
    torque = round(config.pickup_torque_throttle * config.updown_torque_factor)
    motor.set_torques(axis, torque, torque, torque, torque)
    result = motor.move_motor(axis, int(config.sample_bottom), int(config.lift_speed_slow))
    start, readings = monotonic(), [(monotonic(), result.final_position)]
    while monotonic() - start < 1.:
        sleep(.05)
        readings.append((monotonic(), motor.read_position(axis)))
        recent = [position for stamp, position in readings if stamp >= readings[-1][0] - .2001]
        if readings[-1][0] - start >= .2 and max(recent) - min(recent) <= 2:
            break
    position = readings[-1][1]
    motor._check_motion_cancel()
    motor.zero_target_pos(axis)
    motor._check_motion_cancel()
    motor.relabel_pos(axis, position)
    if motor.check_internal_status(axis, 4) == 1:
        raise HardwareSafetyError('The tube is on the specimen, but the top switch is still set.')
    return MoveResult(target=result.target, final_position=position, success=True)


class QueueLiftTransfer:
    gentle = None             # a GentlePickup for thin specimens
    _rest = None              # (time, record, samples, connection) of the last check that every motor is stopped
    _grip_changed_at = None   # when the valve last switched for this transfer

    def __init__(self, table, vacuum, *, monotonic=time.monotonic, twin_feed=None):
        self._twin_feed = twin_feed
        self.table, self.vacuum, self.monotonic = table, vacuum, monotonic
        settings = table.transfer_settings
        delay = settings.get('dropoff_delay_s')
        if (isinstance(delay, bool) or not isinstance(delay, (int, float)) or not math.isfinite(delay)
                or delay < 0 or settings.get('grip_settle_s') != GRIP_SETTLE_S):
            raise HardwareSafetyError('Bind the accepted dropoff delay and legacy grip settling time into the queue motion profile.')
        self.dropoff_delay_s = float(delay)

    def context(self, session):
        session.child_store._owned()
        value = session.store.latest_transfer_context(session.token)
        if value is None:
            return None
        state = QueueSpecimenState.read(value, session, self.table.geometry)
        bottom = self.table.motor.config.sample_bottom
        if ((state.sample_height is not None and not 0 < state.sample_height <= abs(bottom))
                or (state.pickup_position_raw is not None and not 0 < state.pickup_position_raw - bottom <= abs(bottom))):
            raise HardwareSafetyError('Original specimen geometry exceeds the accepted lift travel envelope.')
        return state

    def _validate(self, session, field_outputs_off_verified):
        self.table._validate(session)
        if self.dropoff_delay_s != self.table.transfer_settings['dropoff_delay_s']:
            raise HardwareSafetyError('Restore the original queue dropoff settling delay before transfer.')
        self.table._check_cancel()
        from .queue_field_outputs import field_outputs_proof
        field_proof = field_outputs_proof(session, field_outputs_off_verified)
        binding = self.vacuum._queue_binding
        if binding is None or binding.session is not session:
            raise HardwareSafetyError('Specimen transfer requires the original queue vacuum owner.')
        binding._validate_owner()
        if self.vacuum.is_pump_on() is not True:
            raise HardwareSafetyError('Specimen transfer requires acknowledged pump power.')
        return field_proof

    def _state(self, session, phase):
        state = self.context(session)
        if state is None or state.phase != phase:
            raise HardwareSafetyError('Recover the original specimen transfer phase before another lift action.')
        return state

    def _at_slot(self, observations, slot):
        if self.table.slot_from_samples(observations) != slot:
            raise HardwareSafetyError('The specimen lift requires its original registered slot.')

    def _dropoff_target(self, state):
        bottom = self.table.motor.config.sample_bottom
        target = sample_dropoff_position(bottom, state.sample_height, use_xy_table=self.table.geometry.use_xy_table)
        if self.gentle is not None:
            target = bottom + state.sample_height       # set the chip down where it was, without pressing
        if not bottom < target < 0:
            raise HardwareSafetyError('Measured specimen height places dropoff outside the lift envelope.')
        return target

    def _require_supported(self, state, actual):
        """The lift stopped on the returned specimen, or reached the target below it.

        The target is below first contact, as in VB6, so a rigid specimen stops the lift early.
        Counts are from the re-homed zero, where the pickup contact is bottom + height.
        """
        target = self._dropoff_target(state)
        contact = self.table.motor.config.sample_bottom + state.sample_height
        highest = max(target + 150, contact + DROPOFF_HIGH_COUNTS)
        if not target - 150 <= actual <= highest:
            raise HardwareSafetyError(
                f'The specimen is not verified on the floor of cup {state.original_slot}. The lift is at {actual:,d} '
                f'counts. It touched the specimen at {contact:,d} and the drop-off target is {target:,d}.')

    def grip_changed(self):
        """Start the grip or release pause when the valve switches, as VB6 does."""
        self._grip_changed_at = self.monotonic()

    def _delay_after_grip(self, seconds):
        """Wait until the valve has been switched for ``seconds``, counting checks made meanwhile."""
        changed, self._grip_changed_at = self._grip_changed_at, None
        self._delay(seconds if changed is None else min(seconds, seconds - (self.monotonic() - changed)))

    def _still_stopped(self):
        """Confirm the lift is stopped. Check the other axes too, unless that was just done.

        Only the lift moves or carries load between pickup, valve and lift-off. The record
        identity proves that no table or lift move came after the full check.
        """
        rest = self._rest
        if (rest is None or self.table.last_record is not rest[1]
                or not 0 <= self.monotonic() - rest[0] <= REST_MAX_AGE_S
                or self.table.motor._connection_id != rest[3]):
            return (*self.table._stopped(), None)
        samples, error = verify_stopped_in_place(self.table.motor, self.table.axes['updown'], sleep=self.table.sleep)
        return dict(copy.deepcopy(rest[2]), updown=samples), error and f'updown: {error}', rest[0]

    def _delay(self, seconds):
        deadline = self.monotonic() + seconds
        while True:
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                break
            self.table._check_cancel()
            self.table.sleep(min(.05, remaining))
        self.table._check_cancel()

    @pin_epoch
    def _execute(self, session, state, action, command, before, after, *, field_proof=None):
        operation = dict(action=action, transfer_context=state.to_dict(), field_outputs_proof=field_proof)
        if action == 'verify_specimen_vacuum_pose':
            operation['connection_id'] = self.table.motor._connection_id
        child = session.child_store
        token = child.begin('motion', operation, self.table.profile, sample_id=state.sample_id,
            run_id=session.store._queue(session.token)['run_id'])
        emit(self, f"phase_enter:{action}", lambda stamp: ChangerReading(
            stamp, original_slot=state.original_slot, transfer_phase=action,
        ), kind=ValueKind.REQUESTED)
        observations, error, result = [], '', None
        final_state = replace(state, phase='unverified')
        try:
            initial, stop_error, checked_at = self._still_stopped()
            observations.append({'phase': 'before_move', 'axes': initial})
            if checked_at is not None:
                observations[-1]['other_axes_checked_s_ago'] = round(self.monotonic() - checked_at, 3)
            if stop_error:
                raise HardwareSafetyError(stop_error)
            before(initial)
            self.table._check_cancel()
            if command is not None:
                result = command()
                if result.success is not True:
                    raise HardwareSafetyError('Native lift command did not verify completion.')
                observations.append({'phase': 'native_result', 'result': asdict(result)})
            self.table._check_cancel()
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        finally:
            if command is None and not error:
                cleanup, cleanup_error = initial, ''      # nothing moved after the check above
            else:
                checked_at = self.monotonic()
                cleanup, cleanup_error = self.table._stopped()
        if not error and not cleanup_error:
            try:
                if (action == 'verify_specimen_vacuum_pose'
                        and self.table.motor._connection_id != operation['connection_id']):
                    raise HardwareSafetyError('Original motor connection changed during grip pose verification.')
                final_state = after(result, cleanup)
                self.table._check_cancel()
            except Exception as exc:
                error = str(exc) or type(exc).__name__
        if error or cleanup_error:
            final_state = replace(state, phase='unverified')
        record = QueueTableMoveRecord(copy.deepcopy(operation), copy.deepcopy(self.table.profile),
            tuple(observations), tuple({'axis': key, 'samples': values} for key, values in cleanup.items()),
            error, cleanup_error, not error and not cleanup_error,
            schema='rapidpy.queue_lift_transfer.v1', transfer_context=final_state.to_dict())
        self.table.last_record = record
        self._rest = (None if error or cleanup_error else
                      (self.monotonic() if checked_at is None else checked_at, record, cleanup, self.table.motor._connection_id))
        child.finish(token, self.table.profile, record)
        emit(self, f"phase_exit:{action}", lambda stamp: ChangerReading(
            stamp, original_slot=final_state.original_slot, transfer_phase=final_state.phase,
            specimen_held={"picked": False, "lifted": True, "supported": True, "clear": False}.get(final_state.phase),
        ))
        if final_state.phase in ("lifted", "clear"):
            emit(self, "specimen", lambda stamp: WorkflowReading(
                stamp, sample_id=final_state.sample_id, cup=final_state.original_slot,
                confirmed=True, phase="returned" if final_state.phase == "clear" else "lifted",
                sample_height_counts=final_state.sample_height,
            ))
        if not record.safe_state_confirmed:
            raise HardwareSafetyError('Specimen lift remains unverified; original queue ownership is retained: ' + '; '.join(filter(None, (error, cleanup_error))))
        return record

    def verify_vacuum_pose(self, session, *, field_outputs_off_verified=False):
        """Record fresh stopped pickup/support/clearance before changing grip."""
        self._grip_changed_at = None
        field_proof = self._validate(session, field_outputs_off_verified)
        state = self.context(session)
        if state is None or state.phase not in {'picked', 'supported', 'clear'}:
            raise HardwareSafetyError('An original pickup, supported dropoff or cleared specimen pose is required.')
        expected_valve = state.phase == 'supported'
        if self.vacuum.is_valve_connected() is not expected_valve:
            raise HardwareSafetyError('Original vacuum state differs from the specimen grip boundary.')
        def pose(samples):
            self._at_slot(samples, state.original_slot)
            actual = samples['updown'][-1]['position_raw']
            if state.phase == 'clear':
                self.table._clearance(samples)
                if abs(actual) > 150:
                    raise HardwareSafetyError('Released specimen rod clearance is unverified.')
            else:
                if state.phase == 'supported':
                    self._require_supported(state, actual)
                if (state.phase == 'picked' and abs(actual - state.pickup_position_raw) > LIFT_HOLD_COUNTS
                        or self.table.motor.check_internal_status(self.table.axes['updown'], 4) != 0):
                    raise HardwareSafetyError('The original specimen pickup/support pose changed before grip transition.')
        def after(result, samples):
            pose(samples)
            if self.vacuum.is_valve_connected() is not expected_valve:
                raise HardwareSafetyError('Original grip state changed during pose verification.')
            return state
        record = self._execute(session, state, 'verify_specimen_vacuum_pose', None, pose, after,
                               field_proof=field_proof)
        return QueueVacuumPoseProof(self, record)

    def require_vacuum_pose(self, session, proof):
        self.table._validate(session)
        stage = session.store._queue(session.token)['stage']
        if (not isinstance(proof, QueueVacuumPoseProof) or proof.owner is not self
                or not stage or stage['status'] != 'verified' or stage['family'] != 'motion'
                or stage['profile'] != self.table.profile
                or stage['record'] != json.loads(json.dumps(proof.record.to_dict(), allow_nan=False))
                or stage['record']['operation']['action'] != 'verify_specimen_vacuum_pose'
                or not self.table.motor._connection_id
                or stage['record']['operation'].get('connection_id') != self.table.motor._connection_id):
            raise HardwareSafetyError('The latest original native pose evidence is required before changing grip.')
        state = self.context(session)
        if state is None or state.to_dict() != proof.record.transfer_context:
            raise HardwareSafetyError('Original specimen pose evidence no longer matches the live queue.')
        return state

    def pickup(self, session, original_slot, sample_id, *, file_id='', field_outputs_off_verified=False):
        field_proof = self._validate(session, field_outputs_off_verified)
        previous = self.context(session)
        if previous and previous.phase != 'clear':
            raise HardwareSafetyError('Return the original specimen before loading another.')
        state = QueueSpecimenState(session.token, sample_id, self.table.geometry.specimen_slot(original_slot), 'unverified', file_id=file_id)
        QueueSpecimenState.read(state.to_dict(), session, self.table.geometry)
        if self.vacuum.is_valve_connected() is not False:
            raise HardwareSafetyError('Pickup requires the acknowledged gripper valve OFF.')
        def before(samples):
            self._at_slot(samples, state.original_slot)
            self.table._clearance(samples)
        def after(result, samples):
            self._at_slot(samples, state.original_slot)
            actual = samples['updown'][-1]['position_raw']
            height = actual - self.table.motor.config.sample_bottom
            _require_specimen(height, state.original_slot, self._minimum)
            if not 0 < height <= abs(self.table.motor.config.sample_bottom):
                raise HardwareSafetyError('Pickup readback is outside the accepted specimen travel envelope.')
            if self.table.motor.check_internal_status(self.table.axes['updown'], 4) != 0:
                raise HardwareSafetyError('Pickup cannot retain a set top-reference switch.')
            return replace(state, phase='picked', pickup_position_raw=actual)
        return self._execute(session, state, 'specimen_pickup',
            self._touch_down if self.gentle is not None else
            lambda: settled_pickup(self.table.motor, self.table.axes['updown'],
                                   sleep=self.table.sleep, monotonic=self.monotonic), before, after, field_proof=field_proof)

    @property
    def _minimum(self):
        # A gentle pickup is followed by a check against the thickness entered, which can still return it.
        return MIN_SPECIMEN_COUNTS if self.gentle is None else 1

    def _touch_down(self):
        from .gentle_pickup import touch_down
        return touch_down(self.table.motor, self.table.axes['updown'], self.gentle,
                          sleep=self.table.sleep, monotonic=self.monotonic)

    def home_loaded(self, session, *, field_outputs_off_verified=False):
        field_proof = self._validate(session, field_outputs_off_verified)
        state = self._state(session, 'picked')
        if self.vacuum.is_valve_connected() is not True:
            raise HardwareSafetyError('Lift home requires the original acknowledged specimen grip.')
        def before(samples):
            self._at_slot(samples, state.original_slot)
            if abs(samples['updown'][-1]['position_raw'] - state.pickup_position_raw) > LIFT_HOLD_COUNTS:
                raise HardwareSafetyError('The lift moved after the recorded specimen pickup.')
        def command():
            self._delay_after_grip(GRIP_SETTLE_S)
            return self.table.motor.home_to_top(self.table.axes['updown'])
        def after(result, samples):
            self._at_slot(samples, state.original_slot)
            self.table._clearance(samples)
            height = state.pickup_position_raw - self.table.motor.config.sample_bottom - _integer(result.final_position, 'top reference')
            _require_specimen(height, state.original_slot, self._minimum)
            if not 0 < height <= abs(self.table.motor.config.sample_bottom):
                raise HardwareSafetyError('Referenced specimen height is outside the accepted travel envelope.')
            return replace(state, phase='lifted', sample_height=height)
        return self._execute(session, state, 'specimen_home_reference', command, before, after, field_proof=field_proof)

    def raise_loaded_to_clearance(self, session, *, field_outputs_off_verified=False):
        field_proof = self._validate(session, field_outputs_off_verified)
        state = self._state(session, 'lifted')
        if self.vacuum.is_valve_connected() is not True:
            raise HardwareSafetyError('Returning lift requires the original acknowledged specimen grip.')
        def empty(samples):
            slot = self.table.slot_from_samples(samples)
            if not self.table.geometry.is_empty(slot):
                raise HardwareSafetyError('Raise the measured specimen only above a verified empty table location.')
        def after(result, samples):
            empty(samples)
            self.table._clearance(samples)
            if abs(samples['updown'][-1]['position_raw']) > 150:
                raise HardwareSafetyError('Returning specimen lift did not reach zero.')
            return state
        return self._execute(session, state, 'specimen_raise_for_return',
            lambda: self.table.raise_to_top(2), empty, after, field_proof=field_proof)

    def lower_for_dropoff(self, session, *, field_outputs_off_verified=False):
        field_proof = self._validate(session, field_outputs_off_verified)
        state = self._state(session, 'lifted')
        if self.vacuum.is_valve_connected() is not True:
            raise HardwareSafetyError('Dropoff requires the original acknowledged specimen grip.')
        target = self._dropoff_target(state)
        def before(samples):
            self._at_slot(samples, state.original_slot)
            self.table._clearance(samples)
        def after(result, samples):
            self._at_slot(samples, state.original_slot)
            self._require_supported(state, samples['updown'][-1]['position_raw'])
            if self.table.motor.check_internal_status(self.table.axes['updown'], 4) != 0:
                raise HardwareSafetyError('The original-slot supported dropoff pose is unverified.')
            return replace(state, phase='supported')
        # One slow move, as VB6's SampleDropOff. updown_move would back off and press down again.
        motor = self.table.motor
        return self._execute(session, state, 'specimen_supported_dropoff',
            lambda: motor.move_motor(self.table.axes['updown'], target, int(motor.config.lift_speed_slow)), before, after, field_proof=field_proof)

    def clear_after_release(self, session, *, field_outputs_off_verified=False):
        field_proof = self._validate(session, field_outputs_off_verified)
        state = self._state(session, 'supported')
        if self.vacuum.is_valve_connected() is not False:
            raise HardwareSafetyError('Lift clearance requires acknowledged original-slot valve release.')
        def before(samples):
            self._at_slot(samples, state.original_slot)
            self._require_supported(state, samples['updown'][-1]['position_raw'])
        def command():
            self._delay_after_grip(self.dropoff_delay_s)
            return self.table.raise_to_top(1)
        def after(result, samples):
            self._at_slot(samples, state.original_slot)
            self.table._clearance(samples)
            if abs(samples['updown'][-1]['position_raw']) > 150:
                raise HardwareSafetyError('Post-release lift clearance did not reach zero.')
            return replace(state, phase='clear')
        return self._execute(session, state, 'specimen_clear_after_release', command, before, after, field_proof=field_proof)


@dataclass(frozen=True)
class QueueVacuumPoseProof:
    owner: QueueLiftTransfer
    record: QueueTableMoveRecord

    def require(self, session, valve_connected):
        state = self.owner.require_vacuum_pose(session, self)
        if state.phase not in ({'picked'} if valve_connected else {'supported', 'clear'}):
            raise HardwareSafetyError('Native pose evidence does not authorize the requested grip transition.')
        return state.to_dict()
