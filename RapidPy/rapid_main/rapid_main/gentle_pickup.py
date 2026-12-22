"""Lower the empty tube onto a thin specimen slowly, and stop at the first touch.

This is the tray survey's descent. On this station it touched all 100 cups and the lift
still read within 4 counts of zero back at the top switch.
"""
import math

from rapidpy_common.hardware import MoveResult
from rapidpy_common.hardware_safety import HardwareSafetyError

from .tray_survey import ContactDetector, LiftSample, SurveySettings

READING_S = .02


def touch_down(motor, axis, gentle, *, sleep, monotonic):
    config, settings = motor.config, SurveySettings()
    pickup = round(config.pickup_torque_throttle * config.updown_torque_factor)
    full = math.floor(config.updown_torque_factor)
    if not 0 < pickup < full:
        raise HardwareSafetyError('Check the pickup torque. It must be lower than the travel torque.')
    limit = config.sample_bottom - settings.search_below
    if not config.sample_bottom < gentle.slow_from < 0:
        raise HardwareSafetyError('The slow descent must begin above the cup bottom.')
    if motor.read_telemetry(axis).actual_torque is None:
        raise HardwareSafetyError('The lift drive did not report its torque, so the tube can\'t feel the chip.')
    try:
        motor.set_torques(axis, pickup, pickup, pickup, pickup)
        contact, position = _lower(motor, axis, gentle.slow_from, settings.approach_cm_s, gentle, pickup, sleep, monotonic)
        if contact == 'limit':
            contact, position = _lower(motor, axis, limit, settings.creep_cm_s, gentle, pickup, sleep, monotonic)
    finally:
        try:
            motor.stop_holding(axis)
        finally:
            # Target the measured position before restoring torque, so the tube never presses harder.
            motor.enable_driver(axis)
            motor.set_torques(axis, full, full, full, full)
    if contact == 'limit':
        raise HardwareSafetyError('The tube reached its lower limit without touching anything.')
    if motor.check_internal_status(axis, 4) == 1:
        raise HardwareSafetyError('The tube is down but the top switch is still set.')
    return MoveResult(target=config.sample_bottom, final_position=position, success=True)


def _lower(motor, axis, target, cm_s, gentle, torque, sleep, monotonic):
    config = motor.config
    rotation, one_rps = abs(config.turning_motor_full_rotation), abs(config.turning_motor_1rps)
    scale = one_rps / rotation if rotation and one_rps else 2000.
    raw = min(round(cm_s * gentle.counts_per_cm * scale), int(config.lift_speed_slow))
    speed = raw / scale
    start = motor.read_position(axis)
    if target >= start:
        raise HardwareSafetyError('The tube can only search downward.')
    detector = ContactDetector(target, speed, torque * .01 * config.updown_max_torque)
    begun, silent = monotonic(), 0
    motor.move_motor(axis, target, raw, wait_for_stop=False)
    try:
        while True:
            motor._check_motion_cancel(axis)
            sleep(READING_S)
            reading = motor.read_telemetry(axis)
            motor._notify_position(axis, reading.actual_position)
            silent = silent + 1 if reading.actual_torque is None else 0
            if silent >= 5:
                raise HardwareSafetyError('The lift drive stopped reporting its torque.')
            contact = detector.add(LiftSample(monotonic(), reading.actual_position, reading.target_position,
                                              reading.velocity_1 or reading.velocity_2, reading.actual_torque))
            if contact == 'no motion':
                raise HardwareSafetyError('The lift did not move down.')
            if contact:
                break
            if monotonic() - begun > 10 + 3 * (start - target) / speed:
                raise HardwareSafetyError('The lift took too long to come down.')
    finally:
        motor.stop_holding(axis)
    position = motor.read_position(axis)
    for _ in range(20):
        previous = position
        sleep(.05)
        position = motor.read_position(axis)
        if abs(position - previous) < 3:
            break
    motor.enable_driver(axis)
    return contact, position
