# Holder correction in RAPID main

**Implemented in code, bench-untested. The first baseline dry run is pending.**

A weak specimen can change apparent direction when the software subtracts a noisy empty-holder measurement. RapidPy now asks whether the holder has a measurable magnetic moment above the baseline drift. If you see `holder ignored (below drift)`, the specimen was still reduced. Each position used the mean of the two zeros and no holder was subtracted. The message alone says nothing about specimen quality.

See the [technical companion](holder-correction-model.md) for the model and the [archive summary](data/holder_evidence.json) for the numbers behind these plots.

## How a zero error gets into later measurements

A block begins with the rod at the zero position (Z1). The instrument reads four positions a quarter turn apart, then measures a second zero (Z2). Both zeros are three-component vectors. The letter Z in **Z1** and **Z2** labels a zero reading, while the **Z axis** is the rod axis.

VB6 numbers the four positions *i* = 1 through 4 and subtracts the baseline **(1 − i/5) Z1 + (i/5) Z2** at each one. It measures the empty holder over several blocks and averages these adjusted readings separately at each position. That gives four vectors in instrument coordinates. VB6 subtracts the matching vector from every subsequent Up and Down specimen reading until the next holder measurement. RapidPy originally copied this calculation for parity.

![A block from Z1 through four quarter turns to Z2, with a first-zero error tapering at each reading.](site/images/holder/block.svg)

*One axis, schematic. If Z1 is high by δ and Z2 is correct, the four adjusted readings inherit −80%, −60%, −40% and −20% of that error.*

A zero error in the empty-holder run can therefore travel with the installed correction through many specimens. The archived `.UP` rows contain the specimen zeros (`Z`), readings (`S`) and applied holder vectors (`H`). They omit the original empty-holder blocks.

## What changed between two JP1 measurements?

In `Iron_Formation/JP1-/TT 687.UP` on 8 December 2026, the holder applied at 14:45:57 had Z components **(−2.220, −1.732, −1.277, −0.705)**. At 14:50:05 they were **(+0.274, +0.214, −0.013, −0.074)**. Both sets are in 10⁻³ raw SQUID units. These times identify specimen records where the correction was used.

![Four XY arrows, their Fourier amplitudes and two sets of JP1 holder Z readings.](site/images/holder/anatomy.svg)

*The turning XY component has amplitude 1.048 × 10⁻³. The first Z series tracks the dashed prediction for a first zero high by 2.8 × 10⁻³. The later Z values cluster near zero.*

A first zero taken before the counter settles would produce a similar ramp. This is a hypothesis for the dry run. The missing holder zeros prevent a direct test here.

## How well did the holder repeat?

![Timeline of installed holder sizes and changes less than three hours apart, against the distribution of specimen zero drifts.](site/images/holder/repeatability.svg)

*Each point represents one installed holder or one change. The band spans the middle half of specimen block drifts. The dashed line marks their median.*

Across **1,060 distinct corrections**, the median size was **1.35 × 10⁻³** raw SQUID units. For the **846** consecutive pairs less than three hours apart, the median change was **0.986 × 10⁻³**. The median of each change divided by the preceding size was **0.674**. A new measurement often moved by a substantial fraction of the holder signal.

For size, take the 3D length at each position and average the four lengths. For change, subtract corresponding vectors first, then average their lengths. For drift, take the length of **Z2 − Z1** within each specimen block. Its median was **3.32 × 10⁻³**, larger than the typical holder. Raw scales can vary between runs. These pooled values illustrate the problem and cannot set a calibrated threshold for a particular run.

## Which part can be a moment?

A moment attached to the rod turns with it in XY and has constant Z. A fixed instrument contribution, such as induced magnetisation, can also be present. Write each XY reading as `hₖ = xₖ + i·yₖ` with k = 0, 1, 2, 3 and i the imaginary unit. Each coefficient cₘ is the average of `hₖ × exp(−i·m·k·π/2)`.

The **+1** term reconstructs a quarter turn by multiplication by **+i** at each step. It beats the opposite winding in **10,798 of 10,802** strong specimen blocks. We selected these before holder subtraction, after linear baseline correction, by requiring either rotating amplitude to reach 0.01 raw units. This tests the sign without assuming it.

| Median ratio to the amplitude of c₊₁ | Strong specimens | Installed holders |
| --- | ---: | ---: |
| Fixed XY, c₀ | 0.0120 | 0.993 |
| Reverse rotation, c₋₁ | 0.00624 | 0.278 |
| Two-fold XY, c₂ | 0.00531 | 0.202 |
| Z range, maximum minus minimum | 0.0209 | 0.498 |

![Log-scale comparison of reverse, two-fold and Z-range ratios for specimens and holders.](site/images/holder/modes.svg)

*Boxes span the middle half of each distribution. The two-fold term alternates between positions 1 and 3 as a pair and positions 2 and 4 as a pair.*

The reverse rotation, two-fold pattern and Z variation are inconsistent with a single rigid moment. Their large relative size in the holder records is consistent with residual drift. Drift can leak into the turning component and the mean Z too.

## How RapidPy decides

For each empty-holder block RapidPy fits the turning XY component and mean Z in the rod frame, calibrated in emu. It excludes fixed XY, reverse rotation, the two-fold term and departures from mean Z. It estimates the uncertainty of the holder moment from block-to-block scatter.

Use the holder only when **|holder moment| > max(holder_drift_factor × median holder-block zero drift, holder_sigma_factor × uncertainty)**. All three magnitudes are in emu.

| Setting | Operator meaning |
| --- | --- |
| `holder_drift_factor` | Defaults to 1.0. The moment must exceed this multiple of the median holder-block drift. |
| `holder_sigma_factor` | Defaults to 3. The moment must also exceed this multiple of its uncertainty. |
| `holder_model = vb6_raw` | Selects the exact VB6 per-position calculation for comparison runs. |

- **Above both limits** — Reduce the specimen with the interpolated baseline and no per-position holder. Convert the fitted holder moment to the specimen's Up or Down frame and subtract it in emu. This handles different SQUID ranges.
- **At or below either limit** — Subtract **(Z1 + Z2)/2** from each position and ignore the holder. The log reads `holder ignored (below drift)`. The scatter limit can also trigger this message.

## How much can a weak direction move?

![VB6 and proxy signed X, Y and Z components for Down measurements of JP1-3b and JP1-4a.](site/images/holder/weak.svg)

*Two Down blocks from `Iron_Formation/JP1-/TT 685.UP`, 8 December 2026. The angles compare the two calculated vectors for each block. They do not measure accuracy.*

For this illustration we fit a moment from the saved H rows, assume equal scales and use **each specimen block's own zero drift** in place of the holder-block median. The archive lacks the holder scatter, range and calibration information needed for a full replay. We omit the uncertainty test. Both examples already fall below the drift limit alone.

| Specimen | Time | Holder magnitude | Drift proxy | Angle between results |
| --- | --- | ---: | ---: | ---: |
| JP1-3b | 11:15:44 | 1.923 | 2.384 | 124.6° |
| JP1-4a | 11:18:21 | 1.923 | 3.933 | 92.3° |

Magnitudes are in 10⁻³ raw SQUID units. Both examples switch to the mean zero and skip holder subtraction. With equal scales and the same interpolated baseline, subtracting before or after averaging gives the same mean by linearity. The large shifts here come from changing the baseline and dropping the correction together. These two selected examples cannot establish how often this happens or which answer is closer to the true direction.

## First baseline dry run

1. Repeat the empty-holder measurement across runs. Compare fitted moments, scatter and changes between runs.
2. Check how the first zero settles after the counter reset. Compare the observed Z ramp with the interpolation prediction.
3. Count how often the holder clears both limits. Retain the holder zeros, individual blocks, ranges and decision log so each result can be checked against `vb6_raw`.

## Reproducing the evidence

Run [the offline script](../tools/holder_evidence.py) from the repository root with NumPy available. Replace `DATASET` with the archive root. The second argument is the output directory.

```text
python -I tools/holder_evidence.py DATASET docs --since 2026-01-01
```

The archive was still syncing. For this snapshot we added `--available-before 2026-12-14T10:52:00` to include files already present at that local time, using Windows creation times. Omit this option on a different copy. The script parsed 11,001 complete blocks from 761 files modified since 1 January. It excluded 131 undated or earlier blocks from the analysis. The remaining 10,870 include repeated specimen rows when an Up reading appears again in a combined export. The specimen statistics therefore count archived blocks. Multiple blocks can come from one specimen.

Each distinct tuple of twelve H values counts once, at its earliest observed use. Identical corrections cannot be distinguished. Consecutive records are ordered across the archive, so close times alone do not establish an unchanged holder or range.

### Source references

- [VB6/MeasurementBlock.cls](../VB6/MeasurementBlock.cls) defines `BaselineAdjustedSample`. [VB6/MeasurementBlocks.cls](../VB6/MeasurementBlocks.cls) computes `AverageBlock`. [VB6/modMeasure.bas](../VB6/modMeasure.bas) installs the result.
- [RapidPy/rapid_main/rapid_main/acquisition.py](../RapidPy/rapid_main/rapid_main/acquisition.py) handles acquisition and ranges. [RapidPy/rapid_main/rapid_main/magnetometer.py](../RapidPy/rapid_main/rapid_main/magnetometer.py) contains the parity calculation and orientation transforms in `reduce_bracketed_measurement`. [RapidPy/rapid_main/rapid_main/io/legacy_up.py](../RapidPy/rapid_main/rapid_main/io/legacy_up.py) describes the saved fields.
