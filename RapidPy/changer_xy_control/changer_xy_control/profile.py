"""Shared conversion of changer INI sections. No filesystem or hardware access."""
from __future__ import annotations

import configparser
from dataclasses import dataclass, field
from pathlib import Path

from rapidpy_common.hardware import MotorAxisConfig, MotorControllerConfig

MOTION_DEFAULTS = MotorControllerConfig()


@dataclass(slots=True)
class HoleCalibration:
    hole: int
    x: int | None = None
    y: int | None = None


@dataclass(slots=True)
class SettingsProfile:
    path: Path
    slot_min: int
    slot_max: int
    motion_defaults: MotorControllerConfig
    x_axis: MotorAxisConfig
    y_axis: MotorAxisConfig
    updown_axis: MotorAxisConfig
    xy_home_x: int = 0
    xy_home_y: int = 0
    updown_motor_1cm: int = 0
    calibrations: list[HoleCalibration] = field(default_factory=list)


def _parse_ini_number(raw_value: str | None, default: float) -> float:
    if raw_value is None:
        return default
    text = raw_value.strip()
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        return default


def _parse_ini_int(raw_value: str | None, default: int) -> int:
    return int(round(_parse_ini_number(raw_value, float(default))))


def _new_settings_config() -> configparser.ConfigParser:
    config = configparser.ConfigParser(interpolation=None)
    config.optionxform = str
    return config


def _settings_profile_from_config(settings_path: Path, config: configparser.ConfigParser) -> SettingsProfile:

    sample_section = config["SampleChanger"] if config.has_section("SampleChanger") else {}
    motor_section = config["SteppingMotor"] if config.has_section("SteppingMotor") else {}
    program_section = config["MotorPrograms"] if config.has_section("MotorPrograms") else {}
    table_section = config["XYTable"] if config.has_section("XYTable") else {}

    slot_min = _parse_ini_int(sample_section.get("SlotMin"), MOTION_DEFAULTS.slot_min)
    slot_max = _parse_ini_int(sample_section.get("SlotMax"), MOTION_DEFAULTS.slot_max - 1)
    motion_defaults = MotorControllerConfig(
        slot_min=slot_min,
        slot_max=slot_max,
        one_step=_parse_ini_int(sample_section.get("OneStep"), MOTION_DEFAULTS.one_step),
        sample_hole_alignment_offset=_parse_ini_int(
            motor_section.get("SampleHoleAlignmentOffset"),
            MOTION_DEFAULTS.sample_hole_alignment_offset,
        ),
        changer_speed=_parse_ini_int(motor_section.get("ChangerSpeed"), MOTION_DEFAULTS.changer_speed),
        turner_speed=_parse_ini_int(motor_section.get("TurnerSpeed"), MOTION_DEFAULTS.turner_speed),
        turning_motor_full_rotation=_parse_ini_int(
            motor_section.get("TurningMotorFullRotation"),
            MOTION_DEFAULTS.turning_motor_full_rotation,
        ),
        turning_motor_1rps=_parse_ini_int(motor_section.get("TurningMotor1rps"), MOTION_DEFAULTS.turning_motor_1rps),
        lift_speed_slow=_parse_ini_int(motor_section.get("LiftSpeedSlow"), MOTION_DEFAULTS.lift_speed_slow),
        lift_speed_normal=_parse_ini_int(motor_section.get("LiftSpeedNormal"), MOTION_DEFAULTS.lift_speed_normal),
        lift_speed_fast=_parse_ini_int(motor_section.get("LiftSpeedFast"), MOTION_DEFAULTS.lift_speed_fast),
        lift_acceleration=_parse_ini_int(motor_section.get("LiftAcceleration"), MOTION_DEFAULTS.lift_acceleration),
        meas_pos=_parse_ini_int(motor_section.get("MeasPos"), MOTION_DEFAULTS.meas_pos),
        sample_bottom=_parse_ini_int(motor_section.get("SampleBottom"), MOTION_DEFAULTS.sample_bottom),
        sample_height=_parse_ini_int(motor_section.get("SampleTop"), MOTION_DEFAULTS.sample_bottom + MOTION_DEFAULTS.sample_height)
        - _parse_ini_int(motor_section.get("SampleBottom"), MOTION_DEFAULTS.sample_bottom),
        updown_torque_factor=_parse_ini_int(
            motor_section.get("UpDownTorqueFactor"),
            MOTION_DEFAULTS.updown_torque_factor,
        ),
        pickup_torque_throttle=float(
            _parse_ini_number(motor_section.get("PickupTorqueThrottle"), MOTION_DEFAULTS.pickup_torque_throttle)
        ),
        xy_neg_homing_distance=MOTION_DEFAULTS.xy_neg_homing_distance,
        xy_pos_homing_distance=MOTION_DEFAULTS.xy_pos_homing_distance,
        xy_corner_distance=MOTION_DEFAULTS.xy_corner_distance,
    )

    changer_address = _parse_ini_int(program_section.get("MotorIDChanger"), 16)
    changer_y_address = _parse_ini_int(program_section.get("MotorIDChangerY"), 16)
    updown_address = _parse_ini_int(program_section.get("MotorIDUpDown"), 16)

    calibrations: list[HoleCalibration] = []
    for hole in range(slot_min, slot_max + 1):
        x_key = f"XY{hole}X"
        y_key = f"XY{hole}Y"
        raw_x = table_section.get(x_key, "").strip()
        raw_y = table_section.get(y_key, "").strip()
        if not raw_x or not raw_y:
            continue
        try:
            calibrations.append(HoleCalibration(hole=hole, x=int(raw_x), y=int(raw_y)))
        except ValueError:
            continue

    return SettingsProfile(
        path=settings_path,
        slot_min=slot_min,
        slot_max=slot_max,
        motion_defaults=motion_defaults,
        x_axis=MotorAxisConfig("ChangerX", 1, changer_address),
        y_axis=MotorAxisConfig("ChangerY", 4, changer_y_address),
        updown_axis=MotorAxisConfig("UpDown", 3, updown_address),
        xy_home_x=_parse_ini_int(table_section.get("XYHomeX"), 0),
        xy_home_y=_parse_ini_int(table_section.get("XYHomeY"), 0),
        updown_motor_1cm=_parse_ini_int(motor_section.get("UpDownMotor1cm"), 0),
        calibrations=calibrations,
    )
