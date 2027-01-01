"""Empty-rod model, installation, and specimen reduction and replay."""
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest

from rapid_main.acquisition_evidence import canonical, restore_block
from rapid_main.config import AppConfig
from rapid_main.holder_measurement import HolderMeasurementService
from rapid_main.holder_model import fit_holder
from rapid_main.specimen_reduction import reduce_specimen
from rapid_main.block_statistics import block_collection_statistics, paired_block_statistics
from rapid_main.holder_state import HolderCorrection, HolderStateError, HolderStateStore, ZERO_POSITION4
from rapid_main.magnetometer import (
    BracketedMeasurementBlock, FluxCountDiscontinuityError, ObservationIntegrityError, reduce_bracketed_measurement,
)

ZERO = (0., 0., 0.)
JP1 = (
    (-1.8643923e-3, 5.5056901e-4, 2.7414985e-4),
    (-1.9602463e-4, 1.0093780e-3, 2.1395970e-4),
    (-6.4730620e-4, 1.9728580e-3, -1.3391503e-5),
    (-1.6227971e-3, 8.4878899e-4, -7.3563751e-5),
)


def instrument(moment, factor=1., up=True):
    # Independent inverse of the four CorrectedSample permutations.
    x, y, z = (v / factor for v in moment)
    if not up:
        y, z = -y, -z
    return ((x, -y, z), (y, x, z), (-x, y, z), (-y, -x, z))


def add(a, b):
    return tuple(tuple(x + y for x, y in zip(left, right)) for left, right in zip(a, b))


def measure(store, *blocks, **options):
    return HolderMeasurementService(iter(blocks).__next__, store, averaging_cycles=len(blocks),
                                    **options).measure(holder_id="test")


class HolderModelTests(unittest.TestCase):
    def assertVector(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for value, target in zip(actual, expected):
            self.assertAlmostEqual(value, target, delta=1e-14)

    def test_rod_never_flips_and_uses_its_own_gains_and_range(self):
        holder = (2., -3., 7.)
        gains = (2., 4., 8.)
        factor = .125
        offset = ((.5, -.75, 0.),) * 4
        readings = add(instrument(tuple(v / g for v, g in zip(holder, gains)), factor), offset)
        store = HolderStateStore()
        outcome = measure(store, BracketedMeasurementBlock(
            ZERO, readings, ZERO, range_factor=factor, axis_calibration=gains, is_up=False))
        self.assertTrue(outcome.installed, outcome.rejection_reason)
        fit = store.current.fit
        self.assertEqual(fit.decision, "subtracted")
        self.assertEqual(fit.c0, offset[0][:2])
        self.assertEqual(fit.c_plus, (8., 6.))
        self.assertEqual(fit.moment_emu, holder)
        self.assertEqual(store.positions_for(), ZERO_POSITION4)
        self.assertIn("above drift", outcome.summary)
        self.assertIn("subtracted from specimens", outcome.summary)
        for scale in (factor, .03125):
            for sample in (ZERO, (12., -4., -2.)):
                sides = []
                for up in (True, False):
                    with self.subTest(up=up, scale=scale, sample=sample):
                        # The sample is inverted for Down. The empty rod is identical on both sides.
                        gains = (4., 2., 1.)
                        rod = instrument(tuple(v / g for v, g in zip(holder, gains)), scale)
                        specimen = instrument(tuple(v / g for v, g in zip(sample, gains)), scale, up)
                        positions = add(add(rod, specimen), offset)
                        block = BracketedMeasurementBlock(ZERO, positions, ZERO, is_up=up,
                            range_factor=scale, axis_calibration=gains,
                            holder_decision=store.current.specimen_path, holder_moment_emu=fit.moment_emu)
                        sides.append(block)
                        result = reduce_specimen(block)
                        self.assertEqual(result.moment_emu, sample)
                        self.assertEqual(result.baseline_adjusted_raw, positions)
                        self.assertEqual(result.induced_raw[:2], offset[0][:2])
                        ratio = math.hypot(*sample) / math.hypot(*holder)
                        self.assertEqual(result.sig_holder, ratio)
                        self.assertEqual(block_collection_statistics([block]).sig_holder, ratio)
                pair = paired_block_statistics(sides[:1], sides[1:])
                self.assertEqual(pair.moment_emu, sample)
                self.assertEqual(pair.sig_holder, ratio)

    def test_median_drift_gates_clean_signal_and_uses_calibrated_vector_lengths(self):
        def source(drift):
            baseline = tuple(tuple(v * (k / 5) for v in drift) for k in range(1, 5))
            return BracketedMeasurementBlock(ZERO, add(instrument((0., 0., .004)), baseline),
                drift, range_factor=1e-5, axis_calibration=(2., 1., 1.))
        blocks = [source(d) for d in ((.0015, .004, 0.), ZERO, (0., .019, 0.))]
        fit = measure(HolderStateStore(), *blocks).correction.fit
        self.assertAlmostEqual(fit.drift_scale, 5e-8, delta=1e-20)
        self.assertEqual(fit.uncertainty, 0.)
        self.assertEqual(fit.decision, "ignored")
        self.assertEqual(measure(HolderStateStore(), *blocks, drift_factor=.5).correction.decision,
                         "subtracted")
        # Equality fails each gate even when the other limit is zero.
        signal = instrument((1., 0., 0.))
        self.assertEqual(fit_holder([signal], drifts=[(1., 0., 0.)]).decision, "ignored")
        noise = tuple((x, 0., 0.) for x in (1., -1., 1., -1.))
        noisy = add(instrument((3., 0., 0.)), noise)
        self.assertEqual(fit_holder([noisy]).decision, "ignored")
        self.assertEqual(fit_holder([noisy], sigma_factor=2.9).decision, "subtracted")

    def test_original_validation_runs_for_every_path(self):
        for path in ("subtracted", "ignored", "none", "vb6_raw"):
            block = BracketedMeasurementBlock(ZERO, instrument((1., 2., 3.)), ZERO,
                holder_decision=path, holder_moment_emu=(1., 2., 3.) if path == "subtracted" else ZERO)
            with self.subTest(path=path):
                with self.assertRaises(FluxCountDiscontinuityError):
                    reduce_specimen(replace(block, zero_after=(.106, 0., 0.)))
                with self.assertRaisesRegex(FluxCountDiscontinuityError, "staircase"):
                    reduce_specimen(replace(block, positions=tuple((x, 0., 0.) for x in range(4))))
                with self.assertRaises(ObservationIntegrityError):
                    reduce_specimen(replace(block, observations=(None,)))

    def test_counter_rotation_twofold_and_fixed_xy_have_no_rod_moment(self):
        for field, values in (("c_minus", (1, -1j, -1, 1j)), ("c2", (1, -1, 1, -1)),
                              ("c0", (1, 1, 1, 1))):
            block = tuple((v.real, v.imag, 0.) for v in values)
            fit = fit_holder([block])
            self.assertEqual(getattr(fit, field), (1., 0.))
            self.assertEqual(fit.moment_raw, ZERO)
            self.assertEqual(fit.decision, "ignored")
            self.assertEqual(fit.residual_rms, 0. if field == "c0" else 1.)

    def test_z_ramp_has_a_mean_but_no_installed_moment(self):
        ramp = tuple((0., 0., .002 * k) for k in (.8, .6, .4, .2))
        fit = fit_holder([ramp])
        self.assertAlmostEqual(fit.mean_z, .001)
        self.assertAlmostEqual(fit.z_spread, .002 * math.sqrt(.05))
        self.assertAlmostEqual(fit.significance, math.sqrt(5))
        self.assertEqual(fit.decision, "ignored")
        self.assertGreater(fit.magnitude_emu, 0.)

    def test_repeatable_signal_projects_out_artefacts_and_pools_block_noise(self):
        rod = instrument((1., 2., -3.))
        drift = tuple((x, 0., x) for x in (.01, -.01, .01, -.01))
        opposite = tuple(tuple(-v for v in row) for row in drift)
        fit = fit_holder([add(rod, d) for d in (drift, drift, opposite)])
        self.assertEqual(fit.decision, "subtracted")
        self.assertEqual(fit.warnings, ())
        self.assertEqual(fit.block_count, 3)
        self.assertAlmostEqual(fit.residual_rms, .01 * math.sqrt(2))
        self.assertAlmostEqual(fit.uncertainty, fit.residual_rms)
        self.assertNotEqual(fit.physical_positions, fit.raw_mean)
        for row, expected in zip(fit.physical_positions, rod):
            self.assertVector(row, expected)
        self.assertIn("subtract", fit.summary())

    def test_scatter_of_physical_parameters_limits_significance(self):
        a = instrument((3., 0., 0.))
        b = add(instrument((-1., 0., 0.)), ((0., 2., 0.),) * 4)
        fit = fit_holder([a, b])
        self.assertAlmostEqual(fit.standard_error, math.sqrt(5))
        self.assertAlmostEqual(fit.uncertainty, fit.standard_error)
        self.assertEqual(fit.decision, "ignored")
        self.assertIn("scatter", fit.summary())
        self.assertEqual(fit_holder([a, b], sigma_factor=.4).decision, "subtracted")

    def test_service_replaces_decision_and_retains_evidence(self):
        store = HolderStateStore()
        signal = instrument((.01, .02, .03))
        artefact = tuple((x, 0., x) for x in (.001, -.001, .001, -.001))
        block = BracketedMeasurementBlock(ZERO, add(signal, artefact), ZERO)
        first = measure(store, block, block, block)
        self.assertEqual(first.correction.decision, "subtracted")
        second = measure(store, replace(block, positions=JP1))
        self.assertTrue(second.installed)
        self.assertIs(second.previous, first.correction)
        self.assertEqual(store.require_valid().positions, JP1)
        self.assertEqual(store.current.decision, "ignored")
        self.assertEqual(store.current.fit.raw_mean, JP1)

    def test_holder_evidence_restores_six_timestamped_observations(self):
        from rapid_main.acquisition import BlockContext
        from tests.test_acquisition import _build_service

        service, *_ = _build_service()  # Injected clock, transport and motion.
        block = service.acquire(context=BlockContext(is_holder_block=True)).block
        outcome = measure(HolderStateStore(), block)
        self.assertTrue(outcome.installed, outcome.rejection_reason)
        packet = json.loads(outcome.correction.collection_evidence_json)
        restored = restore_block(packet["blocks"][0])
        self.assertEqual(restored, block)
        self.assertEqual([o.role for o in restored.observations],
                         ["zero-before", "position-1", "position-2", "position-3", "position-4", "zero-after"])
        for observation in restored.observations:
            self.assertTrue(observation.started_iso)
            self.assertTrue(observation.completed_iso)

    def test_jp1_is_ignored_and_average_baseline_is_used_even_without_holder(self):
        store = HolderStateStore()
        outcome = measure(store, BracketedMeasurementBlock(ZERO, JP1, ZERO))
        self.assertTrue(outcome.installed)
        fit = store.current.fit
        self.assertIsNone(fit.standard_error)
        self.assertAlmostEqual(fit.significance, 1.72260832634)
        self.assertEqual(store.positions_for(), ZERO_POSITION4)
        self.assertEqual(outcome.summary, store.status().summary)
        for text in ("below drift", "ignored", "σ", "Drift", "N=1", "3 blocks", "average baseline", "emu"):
            self.assertIn(text, outcome.summary)
        # Midpoint (1,2,.0035) leaves XY (3,-2),(2,3),(-3,2),(-2,-3).
        # Each rotates to (3,2) while a linear XY baseline changes the mean.
        block = BracketedMeasurementBlock((.995, 1.998, .001),
            ((4., 0., .010), (3., 5., .010), (-2., 4., .010), (-1., -1., .010)),
            (1.005, 2.002, .006), range_factor=1.)
        for path in ("", store.current.specimen_path):
            result = reduce_specimen(replace(block, holder_decision=path))
            self.assertVector(result.moment_emu, (3., 2., .0065))
            for row in result.holder_frame_raw:
                self.assertVector(row, (3., 2., .0065))
            self.assertVector(result.drift_raw, (.01, .004, .005))
            self.assertNotEqual(result.moment_emu, reduce_bracketed_measurement(block).moment_emu)

    def test_configuration_round_trip_and_comparison_uses_exact_baseline_mean(self):
        cfg = AppConfig()
        self.assertEqual(cfg.squid.holder_model, "moment")
        self.assertEqual((cfg.squid.holder_drift_factor, cfg.squid.holder_sigma_factor), (1., 3.))
        cfg.squid.holder_sigma_factor = 1.5
        cfg.squid.holder_drift_factor = 2.
        cfg.squid.holder_warning_fraction = 1.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"squid": {"holder_model": "physical"}}))
            self.assertEqual(AppConfig.load(path).squid.holder_model, "moment")
            cfg.save(path)
            settings = AppConfig.load(path).squid
            self.assertEqual(settings.holder_drift_factor, 2.)
            fit = fit_holder([JP1], **settings.holder_fit_options())
            self.assertEqual(fit.decision, "subtracted")
            self.assertNotIn("Drift", fit.summary())
            cfg.squid.holder_model = "vb6_raw"
            cfg.save(path)
            settings = AppConfig.load(path).squid
        blocks = [BracketedMeasurementBlock(ZERO, JP1, (0., 0., z)) for z in (.001, .002)]
        store = HolderStateStore()
        outcome = measure(store, *blocks, **settings.holder_fit_options())
        self.assertEqual(outcome.correction.holder_model, "vb6_raw")
        expected = tuple(tuple(math.fsum(r.baseline_adjusted_raw[k][j] / 2 for r in outcome.results)
                               for j in range(3)) for k in range(4))
        self.assertEqual(store.positions_for(), expected)
        sample = BracketedMeasurementBlock(ZERO, instrument((1., 2., 3.)), (.01, 0., 0.),
            holder_positions=store.positions_for(), holder_decision=store.current.specimen_path,
            range_factor=1., is_up=False)
        self.assertEqual(reduce_specimen(sample), reduce_bracketed_measurement(sample))

    def test_replay_checks_fit_and_rejected_block_preserves_prior_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "holder.json"
            store = HolderStateStore(path)
            good = BracketedMeasurementBlock(ZERO, instrument((2., 1., 3.)), ZERO)
            original = measure(store, good).correction
            self.assertTrue(math.isinf(original.fit.significance))
            self.assertEqual(HolderStateStore(path).current, original)
            before = path.read_bytes()
            bad = replace(good, zero_after=(.106, 0., 0.))
            self.assertFalse(measure(store, good, bad).installed)
            self.assertIs(store.current, original)
            self.assertEqual(path.read_bytes(), before)
            with self.assertRaises(HolderStateError):
                store.install(replace(original, fit=replace(original.fit, significance=1.)))
            packet = json.loads(original.collection_evidence_json)
            packet["fit"]["c_plus"][0] += 1.
            text = canonical(packet)
            with self.assertRaisesRegex(HolderStateError, "fit disagrees"):
                store.install(replace(original, collection_evidence_json=text,
                                      collection_sha256=hashlib.sha256(text.encode()).hexdigest()))

    def test_previous_physical_json_loads_and_rechecks_drift_without_writing(self):
        drift = .01
        source = BracketedMeasurementBlock(ZERO, tuple((drift * (k / 5), 0., .001)
            for k in range(1, 5)), (drift, 0., 0.))
        payload = measure(HolderStateStore(), source).correction.to_dict()
        packet = json.loads(payload["collection_evidence_json"])
        packet["schema"] = "rapidpy.holder_collection.v2"
        packet["blocks"][0].pop("holder_decision")
        packet["blocks"][0].pop("holder_moment_emu")
        old = packet["fit"]
        for key in ("moment_emu", "drift_scale", "drift_factor", "sigma_factor", "holder_model", "decision"):
            del old[key]
        old.update(threshold=3., install_mode="physical")
        payload["fit"] = old
        payload["collection_evidence_json"] = canonical(packet)
        payload["collection_sha256"] = hashlib.sha256(canonical(packet).encode()).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "holder.json"
            path.write_text(json.dumps(payload))
            restored = HolderStateStore(path).current
            self.assertEqual(restored.decision, "ignored")
            self.assertEqual(restored.fit.drift_scale, drift * source.range_factor)
            self.assertEqual(path.read_text(), json.dumps(payload))
            restored.verify_collection()

    def test_legacy_v1_packet_retains_raw_positions_and_version(self):
        block = BracketedMeasurementBlock(ZERO, JP1, ZERO)
        payload = measure(HolderStateStore(), block, block, holder_model="vb6_raw").correction.to_dict()
        payload.pop("fit")
        packet = json.loads(payload["collection_evidence_json"])
        packet.pop("fit")
        for raw in packet["blocks"]:
            raw.pop("holder_decision")
            raw.pop("holder_moment_emu")
        packet["schema"] = "rapidpy.holder_collection.v1"
        payload["collection_evidence_json"] = canonical(packet)
        digest = hashlib.sha256(canonical(packet).encode()).hexdigest()
        payload["collection_sha256"] = digest
        legacy = HolderCorrection.from_dict(json.loads(json.dumps(payload)))
        legacy.verify_collection()
        self.assertEqual(legacy.positions, JP1)
        self.assertIsNone(legacy.fit)
        self.assertEqual(legacy.holder_model, "vb6_raw")
        self.assertIn(digest, legacy.record_version)
