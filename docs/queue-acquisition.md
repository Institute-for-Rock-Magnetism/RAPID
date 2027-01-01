# Claimed specimen acquisition

A `QueueHardwareBackend` bound to `QueueSpecimenGeometry` stages public SQUID
and susceptibility reads under the original `QueueWorkflowSession` worker claim.
The acquisition binding includes the original motion, SQUID, calibration and
susceptibility settings. The stage records specimen identity, measured height and
count targets before connection, reset, measurement or motion I/O.

The owned stage token permits its immutable specimen geometry to remain available
during acquisition and cleanup. A pending foreign stage, changed station/settings,
foreign journal, returned specimen or recovery session cannot borrow that geometry.
Count targets must fit the signed 32-bit motor range. Native preflight uses the
owning worker directly; individual adapters retain their bounded I/O deadlines.

SQUID settlement requires the actual returned block to match the completed
`BracketedAcquisition`, original sample/run and count targets, physical audit flags,
successful command evidence and six validated coherent observations. Transport
recovery records accompany the block. Susceptibility requires a new typed record,
the original measured height and target, successful acquisition phases, finite
matching result and verified safe return. Failed bridge records are retained as
failure evidence. A flux-count recovery hook also begins a separate acquisition
stage before motion/reset and cannot replay an unfinished acquisition. It clears and resets
the counters and waits 2.5 s, as VB6 does. The repeated block then resets them again and waits
another 2.5 s before its first zero. A repeat skips the opening turn and lift moves when readback shows
the specimen within 50 counts and 1 degree of zero.

The first zero of each block is compared with that of the last block whose two zeros agreed within 0.02.
If any axis differs by more than 0.02, the queue waits the read delay and
reads it again, then resets the counters and reads it once more. Each look is recorded as
`squid.first_zero_recheck`. The block then goes ahead; these looks never reject it.

A block, of a specimen or the blank holder, is repeated when its two zeros differ by more than 0.1
on any axis, VB6's `JumpThreshold`. A moment of 0.02 emu or more is never
repeated for a jump (VB6's `StrongMom`). After three attempts the last one is kept and named at the end of the queue.

As in VB6, a specimen block is also repeated when its CSD is over the **CSD limit** and its moment is above
2e-8 emu (VB6's `RemeasureCSDThreshold` and `MomMinForRedo`). Strong specimens are included. Both reasons
share the same three attempts. The last one is kept and the queue goes on. The limit is 8° unless it is
changed in **Settings → SQUID**, and a change applies from the next specimen. Importing a VB6 INI replaces
it with that file's `RemeasureCSDThreshold`. Otherwise the value saved in RAPID is used. Any result over the limit
is red in Live Measure and named at the end of the queue, and **Select Reruns by Saved Error Angle** starts
from the same limit. The blank holder is not repeated for its CSD: its moment is near zero, so its
direction means little.

The run log shows each repeat with its reason, each block kept after failing, and each jump above 0.1 in a
strong sample that was accepted. A strong sample whose jump is 0.5% of its moment or more is also named at
the end of the queue. These notes never cause a repeat.

A repeat that starts within 2 s of the previous block's final stop check, with no stage in
between and the same motor connection, uses that check as its starting check.

All four original axes receive independent Stop and register 1/7 checks after
acquisition, including failed instrument I/O. Failed Stop acknowledgement remains
unsafe even if fallback Halt and later telemetry show zero velocity. Identity and
configuration are checked again after cleanup; cancellation before settlement keeps
the stage pending. The immutable linked queue event is published before the stage
can become verified. Publication failure prevents a completed result handoff.

These operations retain the specimen grip and outer queue lifetime. Stage verification
does not establish field outputs off, specimen support, transfer clearance, pressure
telemetry or final release. Scientific block reduction/acceptance remains a separate
requirement. A failed acquisition requires original-panel recovery before another
stage; no recovery replay or grip release is added here.

The distinct blank-holder path now uses this acquisition settlement with zero-height
geometry, holder audit flags and fresh empty-hole checks before I/O and handoff; see
`queue-blank-holder.md`. The full queue coordinator and MeasurementWorker must still
borrow this original claim and invoke geometry binding. Initial station reference,
operator tray inversion, per-file orientation and terminal support/field/stop/vacuum
recovery remain open. No physical instruments were actuated by these tests, and
portable and scientific station qualification remain required.
