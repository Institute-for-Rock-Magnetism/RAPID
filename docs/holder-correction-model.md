# Empty-holder correction

In **Settings → SQUID**, choose **moment** (the default) or **vb6_raw** before
measuring the empty rod. The model and factors apply to the next holder run.
Live Measurement and the queue log show the result. Station acceptance is pending.

| Decision | Specimen baseline at positions 1–4 | Magnetic correction |
| --- | --- | --- |
| Above drift | Interpolate the two zeros with end weights 1/5, 2/5, 3/5, 4/5 | Subtract the rod moment in emu after rotation and averaging |
| Below or equal to either limit, or no holder in moment mode | Use (zero before + zero after) / 2 at every position | Ignore the holder |
| vb6_raw | Interpolate with the same i/5 weights | Subtract the original baseline-adjusted raw holder mean at each position before rotation |

The [specimen reducer](../RapidPy/rapid_main/rapid_main/specimen_reduction.py)
checks the original observations, zero pair and staircase before returning any
result. The two baseline methods have the same mean weight, but the four XY
rotations differ. A drifting X or Y zero can therefore change the final moment.

An ignored holder remains an accepted record with its fit, observations and
any separately measured susceptibility correction. A failed acquisition,
rejection after retries or failed write keeps the previous record. Stale or
invalid records still block use. Susceptibility still requires a bridge reading.

## Why filter the average?

In 411 archived VB6 holder records, the median magnitude of the difference
between the two zeros was 2.6e-3 raw units. Consecutive runs less than three
hours apart differed by 1.06e-3 per position, close to the holder size of
1.29e-3. The counter-rotating and two-fold XY amplitudes were 29% and 20% of
the co-rotating amplitude, and Z varied by 45% of that amplitude. In real
specimens both unwanted XY terms were below 1%. Subtracting all four raw
averages transfers these artefacts to later specimens.

## Rotation and units

Each [bracketed reduction](../RapidPy/rapid_main/rapid_main/magnetometer.py)
uses a blank correction for the empty rod. For position index k from 0 to 3,
the second zero has weight (k + 1)/5. The first zero supplies the balance.
Write the resulting instrument XY as h[k] = x[k] + i y[k] and r[k] = iᵏ.
The [fit](../RapidPy/rapid_main/rapid_main/holder_model.py) uses four orthogonal
components, with each mean taken over the four positions.

| Term | Coefficient | Interpretation |
| --- | --- | --- |
| c0 | mean(h) | Fixed instrument XY, retained in the fitted readings |
| c+1 | mean(h × conjugate(r)) | XY rotating with the rod |
| c−1 | mean(h × r) | Counter-rotation, excluded |
| c2 | mean(h × (−1)ᵏ) | Two-fold or quadrupole term, excluded |

For an Up moment (X, Y, Z), inverting the four position mappings gives
(X, −Y), (Y, X), (−X, Y), (−Y, −X). Thus the instrument signal rotates
by **+90°** per step. The fitted readings have XY = c0 + c+1 × r and
Z = mean(Z). The Up rod moment is (Re c+1, −Im c+1, mean Z). Fixed XY
cancels when the readings rotate back into the rod frame.

Let d be +1 for Up and −1 for Down. The four mappings return XY pairs
(x₁, −d y₁), (y₂, d x₂), (−x₃, d y₃), (−y₄, −d x₄), each with d z.
The rod stays fixed when the specimen flips. Its contribution in the reported
frame is therefore **(Hₓ, d Hᵧ, d H_z)** for the Up rod vector H. Subtract
this vector from the specimen block moment. Each uses its own axis calibration
and range factor. Native reads already include calibration and carry unit
reduction gains. Sig/Holder is the corrected specimen magnitude divided by
the holder magnitude, both in emu. The fixed XY remains in the raw evidence.

## Gate and settings

The following keys live in the `squid` section of the JSON configuration.

| Key | Default | Effect |
| --- | --- | --- |
| `holder_model` | `moment` | Apply the operator rule. The old setting `physical` loads as `moment`. Select `vb6_raw` for legacy comparison. |
| `holder_drift_factor` | 1.0 | Multiply the median drift scale by this factor. |
| `holder_sigma_factor` | 3.0 | Multiply the uncertainty by this factor. |
| `holder_warning_fraction` | 0.25 | Warn when residual RMS exceeds this fraction of the mean co-rotating amplitude. |

For every accepted holder block, convert the difference between its final
and initial zeros to emu and take its Euclidean length. The **drift scale**
is the median of these lengths. The decision is `subtracted` only when

```text
|H| > max(holder_drift_factor × drift scale, holder_sigma_factor × uncertainty)
```

Equality gives `ignored`. The decision uses unrounded values.

The gate uses the length of the **rod moment**, excluding c0. Its uncertainty
is the larger of two quantities.

1. Within each block, sum the squared magnitudes of c−1 and c2 and the mean
   squared Z deviation from that block's mean Z. Average this power across
   blocks and take the square root. Opposite drift in successive blocks still
   counts. This residual RMS is the only noise estimate for one block.
2. For N ≥ 2, fit the five real parameters of c0, c+1 and mean Z in each
   block. Sum the squared distances to their mean, divide by N(N−1) and take
   the square root. This is the combined block-to-block standard error.

The uncertainty is in emu. Warnings about scatter, residuals or fewer than
three blocks do not reject a collection. Four positions alone cannot distinguish
a constant Z bias from an axial moment.

## Reading the result

The [JP1 test fixture](../RapidPy/rapid_main/tests/test_holder_model.py)
contains one block of already adjusted readings, with placeholder zeros and
range factor 1e-5. It gives |H| ≈ 7.66e-9 emu and σ ≈ 4.45e-9 emu. The
3σ limit of about 1.33e-8 emu alone makes the decision **ignored**, whatever
the original drift was. The fixture's zero drift is not a station measurement.

The holder summary gives the moment, drift, uncertainty, limits and accepted
block count. Specimen lines report `holder subtracted` or
`holder ignored (below drift); average baseline`. Native progress JSON stores
the decision and applied Up vector for replay. Legacy .UP files only carry
raw positions and VB6 holder rows. Use the native JSON to reproduce moment
mode. Old records without a fit retain their VB6 vectors. Verified earlier
fit records are re-evaluated in memory from their saved blocks.

## Supervised dry run

1. Compare repeated empty-rod collections at the same range, including runs
   less than three hours apart. Record at least three blocks per collection
   where possible. Compare c+1, mean Z, c0, scatter, residual RMS and gate
   decisions. Check whether large changes track zero drift or a range change.
2. Inspect `holder_correction.json` before replacement. Decode
   `collection_evidence_json` for every accepted block. Compare the queue
   acquisition journal and specimen progress `*-captured.json` files. Each
   native block has zero-before, four positions and zero-after, plus six
   `observations` with `started_iso`, `completed_iso` and per-axis counter,
   DVM, raw and calibrated values. Match the specimen's holder record ID to
   the correction version.
3. Use command times to measure the interval from CLP/reset to the first
   zero. Compare that zero with the ending zero and the next block's first
   zero. Look for a repeatable first-zero offset, Z ramp or elevated residual
   after reset. Review settling before changing timing or lowering the gate.
4. Replay the same specimen blocks with both decisions and the VB6 option.
   Check that a rod alone above drift returns zero in Up and Down. Compare
   a known specimen at two ranges. Inspect all four adjusted readings when
   the average baseline applies.
