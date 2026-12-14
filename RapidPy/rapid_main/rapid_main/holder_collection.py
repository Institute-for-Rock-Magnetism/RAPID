"""Reproducible, immutable evidence for an accepted holder collection."""
from dataclasses import asdict
from functools import lru_cache
import hashlib
import json
import math

from rapid_main.block_statistics import block_collection_statistics
from rapid_main.magnetometer import reduce_bracketed_measurement
from rapid_main.acquisition_evidence import canonical, restore_block
from rapid_main.holder_model import fit_holder

LEGACY_SCHEMA = 'rapidpy.holder_collection.v1'
FIT_SCHEMA = 'rapidpy.holder_collection.v2'
SCHEMA = 'rapidpy.holder_collection.v3'


def derive(blocks):
    blocks = tuple(blocks)
    statistics = block_collection_statistics(blocks, holder_collection=True)
    if len({block.is_up for block in blocks}) != 1:
        raise ValueError('holder collection cannot mix directions')
    if any(any(any(number != 0 for number in vector) for vector in block.holder_positions) for block in blocks):
        raise ValueError('holder collection must use a blank holder correction')
    audits = [block.audit for block in blocks if block.audit is not None]
    if any(audit.is_holder_block is not True for audit in audits):
        raise ValueError('holder collection contains a specimen acquisition')
    identifiers = [audit.block_id for audit in audits if audit.block_id]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError('holder collection repeats an acquisition identity')
    results = tuple(reduce_bracketed_measurement(block) for block in blocks)
    count = len(results)
    magnitude = math.hypot(*statistics.mean_raw)
    induced = tuple(math.fsum(result.induced_raw[axis] / count for result in results) for axis in range(3))
    induced_magnitude = math.hypot(*induced)
    metrics = dict(magnitude_raw=magnitude, magnitude_emu=math.hypot(*statistics.moment_emu),
                   induced_magnitude_raw=induced_magnitude,
                   asymmetry_ratio=induced_magnitude / magnitude if magnitude else 0.,
                   drift_magnitude_raw=math.fsum(math.hypot(*result.drift_raw) / count for result in results),
                   fischer_sd_deg=statistics.fischer_sd_deg)
    canonical(metrics)  # Reject non-finite aggregate values before installation.
    return metrics, statistics, results


def _fit(results, **options):
    block = results[0].block
    return fit_holder((r.baseline_adjusted_raw for r in results),
                      drifts=(r.drift_raw for r in results),
                      axis_calibration=block.axis_calibration, range_factor=block.range_factor,
                      **options)


def make_collection(blocks, *, holder_id, hole, measured_at_iso, **fit_options):
    """Freeze all raw/audit/observation data and bind it to the holder identity."""
    # Round-trip first to detach any caller-owned mutable containers.
    raw_blocks = json.loads(canonical([asdict(block) for block in blocks]))
    frozen_blocks = tuple(restore_block(raw) for raw in raw_blocks)
    metrics, statistics, results = derive(frozen_blocks)
    fit = _fit(results, **fit_options)
    payload = dict(schema=SCHEMA, holder_id=holder_id, hole=hole, measured_at_iso=measured_at_iso,
                   blocks=raw_blocks, positions=fit.raw_mean, fit=fit.to_dict(),
                   metrics=metrics, statistics=statistics.payload())
    text = canonical(payload)
    return text, hashlib.sha256(text.encode('utf-8')).hexdigest(), fit, metrics, results


def verify_collection(text, digest):
    """Check the digest and rederive every aggregate from the retained raw data."""
    if not isinstance(text, str) or not isinstance(digest, str) or hashlib.sha256(text.encode('utf-8')).hexdigest() != digest:
        raise ValueError('holder collection evidence digest changed')
    payload = json.loads(text)
    keys = {'schema', 'holder_id', 'hole', 'measured_at_iso', 'blocks', 'positions', 'metrics', 'statistics'}
    if payload['schema'] in (FIT_SCHEMA, SCHEMA):
        keys.add('fit')
    if set(payload) != keys or payload['schema'] not in (LEGACY_SCHEMA, FIT_SCHEMA, SCHEMA):
        raise ValueError('invalid holder collection schema')
    blocks = tuple(restore_block(raw) for raw in payload['blocks'])
    metrics, statistics, results = derive(blocks)
    if payload['schema'] == SCHEMA:
        saved = payload['fit']
        fit = _fit(results, **{key: saved[key] for key in
                   ('holder_model', 'drift_factor', 'sigma_factor', 'warning_fraction')})
        if canonical(saved) != canonical(fit.to_dict()):
            raise ValueError('holder fit disagrees with raw acquisitions')
        positions = fit.raw_mean
    elif payload['schema'] == FIT_SCHEMA:
        positions = _verify_v2_fit(results, payload['fit'])
    else:
        positions = _fit(results, holder_model='vb6_raw').raw_mean
    if (canonical(payload['positions']) != canonical(positions) or payload['metrics'] != metrics
            or payload['statistics'] != json.loads(canonical(statistics.payload()))):
        raise ValueError('holder collection aggregates disagree with raw acquisitions')
    return payload, blocks, results


@lru_cache(maxsize=8)
def verified_top_fields(text, digest):
    """Cache only an immutable proof summary for immutable evidence strings."""
    payload, blocks, results = verify_collection(text, digest)
    block, result = blocks[-1], results[-1]
    audit = block.audit
    expected = dict(holder_id=payload['holder_id'], hole=payload['hole'],
        measured_at_iso=payload['measured_at_iso'], averaging_cycles=len(blocks),
        positions=payload['positions'], fit=payload.get('fit'), metrics=payload['metrics'], is_up=block.is_up,
        range_factor=block.range_factor, range_label=getattr(audit, 'range_label', ''),
        axis_calibration=getattr(audit, 'axis_calibration_applied', block.axis_calibration),
        raw_positions=block.positions, holder_frame_positions=result.holder_frame_raw,
        zero_before=block.zero_before, zero_after=block.zero_after,
        block_id=getattr(audit, 'block_id', ''), run_id=getattr(audit, 'run_id', ''),
        config_hash=getattr(audit, 'config_hash', ''), operator=getattr(audit, 'operator', ''),
        software_version=getattr(audit, 'software_version', ''), simulated=bool(getattr(audit, 'simulated', False)),
        validation_reason=result.validation.reason, validation_deltas=result.validation.deltas)
    return canonical(expected)


def _verify_v2_fit(results, saved):
    """Reproduce the previous raw-unit, inclusive gate before upgrading it."""
    threshold = saved['threshold']
    fit = fit_holder((r.baseline_adjusted_raw for r in results), sigma_factor=threshold,
                     warning_fraction=saved['warning_fraction'])
    mode = saved['install_mode']
    expected = fit.to_dict()
    for key in ('moment_emu', 'drift_scale', 'drift_factor', 'sigma_factor', 'holder_model', 'decision'):
        del expected[key]
    if mode != 'vb6_raw':
        mode = 'physical' if fit.significance >= threshold else 'zero'
    if mode == 'zero':
        expected['warnings'] = (f"Moment below {threshold:g} times noise, no holder subtraction",
                                *fit.warnings)
    expected.update(install_mode=mode, threshold=threshold)
    if canonical(saved) != canonical(expected):
        raise ValueError('previous holder fit disagrees with raw acquisitions')
    if mode == 'vb6_raw':
        return fit.raw_mean
    return fit.physical_positions if mode == 'physical' else ((0., 0., 0.),) * 4


def upgrade_v2(payload):
    """Re-gate verified pre-moment records in memory, retaining bridge evidence."""
    text, digest = payload['collection_evidence_json'], payload['collection_sha256']
    expected = json.loads(verified_top_fields(text, digest))
    if any(payload[key] != value for key, value in expected.items()):
        raise ValueError('previous holder fields disagree with acquisition collection')
    old = json.loads(text)
    model = 'vb6_raw' if old['fit']['install_mode'] == 'vb6_raw' else 'moment'
    text, digest, fit, _, _ = make_collection(
        (restore_block(raw) for raw in old['blocks']), holder_id=old['holder_id'], hole=old['hole'],
        measured_at_iso=old['measured_at_iso'], holder_model=model,
        warning_fraction=old['fit']['warning_fraction'])
    return dict(payload, collection_evidence_json=text, collection_sha256=digest,
                positions=fit.raw_mean, fit=fit.to_dict())
