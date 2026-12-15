import json
from dataclasses import replace
from math import sqrt
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from rapid_main import config as config_module
from rapid_main.autocal import (
    AttemptStatus, CalibrationPreconditionError, MeterChoice, MeterRange, PeakMode,
    PeakSample, PreconditionCode, ProcedureId, Quality, RepeatAttempt, SweepRequest,
)
from rapid_main.autocal.af import build_plan, cooling_seconds, evaluate, metric, reduce_point, worst_quality
from rapid_main.config import AppConfig, read_config_backup, write_config_backup


def configured(*, active=False):
    cfg = AppConfig()
    cfg.general.operator = "operator"
    cfg.motor_station.lift_counts_per_cm = 100
    af = cfg.af_demag
    af.enabled, af.coil_position, af.calibration_source = True, -1000, "station wiring"
    af.io_rate_hz, af.hold_peak_periods = 1000, 5
    af.ramp_up_min_ms, af.ramp_up_max_ms = 100, 200
    af.ramp_down_min_periods, af.ramp_down_max_periods, af.ramp_down_periods_per_v = 5, 30, 20
    for coil in ("axial", "transverse"):
        for key, value in dict(frequency_hz=50, ramp_up_vps=3, monitor_max_v=1, ramp_max_v=1,
                               max_mT=10, min_mT=0).items():
            setattr(af, f"{coil}_{key}", value)
    if active:
        af.axial_calibrated = True
        af.axial_calibration = [[.2, 2], [.6, 6]]
        af.axial_min_mT, af.axial_max_mT, af.axial_hardware_field_cap_mT = 2, 6, 10
    return cfg


def curve_request(**kwargs):
    return replace(SweepRequest(ProcedureId.AF_CURVE_AXIAL, MeterChoice.AUTO_USB,
                                min_drive_v=.2, max_drive_v=.6, point_count=3), **kwargs)


def point_result(plan, point_index, field, monitor, *, matched=None, deltas=(0, 0, 0)):
    sample = PeakSample("", None, 1, PeakMode.AC_PEAK, field, "mT", None, field, False, True, True)
    attempts = tuple(RepeatAttempt(point_index, i, i, "", "", None,
                                   replace(sample, signed_mT=field + delta), .2, monitor,
                                   None, None, 5, True, AttemptStatus.ACCEPTED, "")
                     for i, delta in enumerate(deltas, 1))
    return reduce_point(plan, plan.points[point_index - 1], MeterRange(1, 100, .001), attempts, matched)


class AutocalPlanningTests(unittest.TestCase):
    def test_module_origin_and_legacy_settings(self):
        path = Path(config_module.__file__).resolve()
        print(f"Autocal imports config from {path}")
        self.assertEqual(path.parents[2], Path(__file__).resolve().parents[3])
        cfg = AppConfig._from_dict({"af_demag": {"axial_max_mT": 10}})
        self.assertEqual(cfg.af_demag.hardware_field_cap("axial"), 10)
        self.assertIsNone(cfg.af_demag.axial_calibration_record_id)
        self.assertIsNone(cfg.af_demag.transverse_calibration_record_id)

    def test_math_and_up_only_proposal(self):
        plan = build_plan(curve_request(include_down=True), configured())
        points = [point_result(plan, i, f, m, deltas=(-.01, 0, .01))
                  for i, (f, m) in enumerate(((2, .2), (4, .4), (6, .6)), 1)]
        points += [point_result(plan, 4, 4.12, .4, matched=points[1]),
                   point_result(plan, 5, 2, .2, matched=points[0])]
        self.assertAlmostEqual(points[1].field_sd_mT, .01)
        self.assertAlmostEqual(points[3].hysteresis_pct, 3)
        _, checks, fit, proposal = evaluate(plan, points)
        self.assertEqual(worst_quality(checks), Quality.WARN)
        self.assertAlmostEqual(fit.slope_mT_per_v, 10, places=9)
        self.assertAlmostEqual(fit.intercept_mT, 0, places=9)
        self.assertEqual(proposal.knots, ((.2, 2), (.4, 4), (.6, 6)))
        _, _, fit, _ = evaluate(plan, (*points[:2], replace(points[2], field_mean_mT=7)))
        for actual, expected in zip(fit.residuals_mT, (1/6, -1/3, 1/6)):
            self.assertAlmostEqual(actual, expected, places=9)
        self.assertAlmostEqual(fit.rmse_mT, sqrt(1/18), places=9)
        tied = replace(points[2], monitor_mean_v=.4)
        self.assertEqual(worst_quality(evaluate(plan, (*points[:2], tied))[1]), Quality.FAIL)

    def test_verify_and_overlap(self):
        plan = build_plan(SweepRequest(ProcedureId.AF_VERIFY_AXIAL, MeterChoice.AUTO_USB), configured(active=True))
        self.assertEqual(plan.request.repeats, 2)
        self.assertEqual([p.ramp.ramp_mode for p in plan.points], [2, 2, 2])
        for point, target in zip(plan.points, (2.8, 4, 5.2)):
            self.assertAlmostEqual(point.target_field_mT, target)
        self.assertEqual(metric("drift", 1, 5, 5, 10).quality, Quality.WARN)
        self.assertEqual(metric("drift", 1, -10, 5, 10).quality, Quality.FAIL)
        curve = build_plan(curve_request(), configured(active=True))
        result = point_result(curve, 1, 1.9, .19)
        self.assertIn("no_overlap", {check.code for check in result.checks})

    def test_cooling_and_backup_validation(self):
        plan = build_plan(curve_request(), configured())
        for monitor, seconds in ((.4, 5), (.6, 17.5), (.8, 30), (None, 30)):
            self.assertAlmostEqual(cooling_seconds(plan, monitor), seconds)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "backup.json"
            cfg = configured()
            write_config_backup(cfg, path)
            payload = json.loads(path.read_text(encoding="utf-8"))
            for low, high in ((4, 30), (30, 5), (5, 301), (float("nan"), 30)):
                with self.subTest(low=low, high=high):
                    cfg.af_demag.calibration_cool_min_s, cfg.af_demag.calibration_cool_max_s = low, high
                    with self.assertRaises(CalibrationPreconditionError) as err:
                        build_plan(curve_request(), cfg)
                    self.assertEqual(err.exception.code, PreconditionCode.INVALID_SETTINGS)
                    payload["config"]["af_demag"].update(calibration_cool_min_s=low, calibration_cool_max_s=high)
                    path.write_text(json.dumps(payload), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        read_config_backup(path)
            cfg.af_demag.calibration_cool_min_s, cfg.af_demag.calibration_cool_max_s = 5, 300
            self.assertEqual(build_plan(curve_request(), cfg).cool_max_s, 300)
            write_config_backup(cfg, path)
            self.assertEqual(read_config_backup(path).af_demag.calibration_cooling(), (5, 300))
