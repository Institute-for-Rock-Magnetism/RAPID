# Durable hardware treatment recovery

Live queue and manual AF, ARM, pulse IRM and RRM now persist an unfinished
operation before treatment motion or field output. The latch is stored at
`~/.rapid/hardware_safety.json`, independently of operator configuration and
measurement destinations. `RAPID_SAFETY_STATE` is an explicit isolated runtime
override used by development tests; it is not an operator setting.

The snapshot retains specimen/run identity, immutable treatment plan, station
wiring/calibration, operation token and latest physical safety evidence. Writes
flush and fsync a temporary file before atomic replacement. A checksum and
strict schema validation make corrupt or unreadable state a blocking error.
Transaction locks serialize journal updates. A separate OS lifetime lease
prevents another app instance from recovering an operation still owned by a
running treatment; the operating system releases this lease after a crash.

Verified physical cleanup clears the pending state. Treatment failure with
verified cleanup may also clear it; failure without verified cleanup, process
interruption and unsuccessful publication keep it pending. Stale tokens and
changed station profiles cannot clear a newer or differently wired operation.
NoComm leaves the physical latch untouched.

On restart, queue preflight, actuator connection and main-app diagnostic leases
block ordinary motion/field work. The manual IRM/ARM recovery control remains
available when its physical adapter is connected. Recovery uses the original
specimen/run identity and publishes its records through the existing worker or
manual artifact index.

Pulse recovery first inhibits firing, zeroes charge, enables bleed, qualifies
capacitor discharge and checks relay clear. Only then may it connect the motor
transport, verify stationary turning, restore reference and home the lift.
The latch remains pending if any required motion return fails. No recovery
charges the capacitor or fires a residual/specimen pulse.

AF/ARM/RRM recovery stops and checks ADwin process status using the existing
VB6 `Get_Par(-100 + ProcessNo)` contract, zeroes the ramp DAC and checks relay
readback on the existing board. It does not boot the ADwin board. Independent
ARM bias cleanup, stationary turning and reference/lift return must succeed
before the operation is verified. Recovery never reapplies AF, ARM bias or spin.
Controller status and output acknowledgements are hardware evidence; physical
field-zero and scientific acceptance still require station validation.

### Shared startup and closeout

The shared lifecycle checks the journal at startup and makes one recovery attempt for an unfinished record the app owns, within that app's supported recovery paths. **Recover now** retries with the original hardware and settings. An output command can release an earlier hold and verify its cleanup before going ahead. Closing stops workers and checks the app's outstanding outputs. If the check fails, **Retry** repeats closeout, **Cancel** leaves the window open, and **Close anyway (outputs NOT verified)** leaves any unresolved record pending. Have the station operator verify the outputs before reusing the instrument.

New standalone diagnostic plans use the `owner_app` key in the plan (`plan.owner_app`) and can specify a `recovery_panel`. The banner names the app or panel that owns the unfinished record. Older records are routed using recognizable family, helper and action fields. For an ambiguous legacy relay test, check whether AF Tuner or AF Clip Test started it. RAPID owns queue stages, including motion and acquisition, and routes them to **Recover Interrupted Queue**. RAPID only attempts automatic startup verification for Clean Coils and DC Motors with the matching backend connected in Hardware mode. Queue and treatment recovery use their operator controls. [Owner routing](../RapidPy/rapidpy_common/startup_closeout.py#L50), [RAPID recovery controls](../RapidPy/rapid_main/rapid_main/safety_recovery.py#L8).

A missing first-run record leaves the physical state of an externally operated instrument unknown. An unreadable safety file stays in place and blocks guarded work. See [AF diagnostic safety](af-diagnostic-safety.md) and the [startup and closeout audit](design/app-startup-closeout-audit.md#implementation-status-2026-12-11) for app-specific scope. Full-system calibration, probe workflows and physical and scientific acceptance remain open.

Earlier treatment-journal validation recorded 724 passing isolated main-app
tests, including 28 safety-store, restart, treatment-ordering, ownership and
recovery regressions. Source UI smoke checks passed for six panels and six
helpers. These checks used injected interfaces.

## USB-234 valves beside XYZ Control

USB-234 Output Test keeps the rod vacuum valve (DIO6) and cooling air (DIO2) in
their own journal and lease, `hardware_safety.valves.json` in the same folder.
XYZ Control is the only app whose operation lease may overlap that one. Every
other app's `operation_lease()` is refused while a valve test is held or
unfinished, and a valve test is refused while any other app holds the station
lease or has an unfinished operation, including an interrupted XYZ move.

The tester takes the valve lease before it checks the station lease. Other apps
take the station lease before they check the valve lease. Two simultaneous
starts therefore cannot both pass. The tester's other outputs use the station
journal and wait for XYZ Control to stop. RAPID Main switches vacuum and moves
the motors itself under one queue lease, so this does not change a run.
