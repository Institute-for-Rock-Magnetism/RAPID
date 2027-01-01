# Claimed specimen lift transfer

`QueueLiftTransfer` uses the actual routed native client, accepted XY geometry and
the original queue-owned vacuum transport. Its motion profile additionally binds
the legacy 0.3-second grip settling time and accepted dropoff delay. The legacy
`Vacuum.DropoffVacuumDelay` now imports into `vacuum.dropoff_delay_s`; missing values
use VB6's one-second default, and invalid/negative/nonfinite values remain unaccepted.

Every lift phase persists its intent and typed specimen context before motor I/O.
The context names the original queue token, specimen/file identity and original slot;
it retains raw pickup position and referenced sample height. Finished evidence uses
`rapidpy.queue_lift_transfer.v1` in the existing immutable queue history. The reader
validates the full linked history even after unrelated acquisition/field events. Any
pending stage returns an unverified transfer phase rather than a completed pose.
Missing publication leaves the original intent pending. Context never authorizes
replaying pickup or homing after restart.

Pickup requires the original slot, lift-top clearance, acknowledged pump ON/valve
OFF and independently verified fields off. Pickup keeps the legacy torque, speed and
relabelling. VB6 then pauses 1 s for the rod to settle; the queue ends that pause once the
lift has stayed within 2 counts for 0.2 s, and never waits longer than 1 s. The phase checks stationary axes, original XY slot,
an unset top switch and a specimen height within accepted lift travel. A height under
150 counts (1.6 mm) means the lift reached the cup floor: the stage fails with
"No specimen was found in cup N" before the valve opens.

Loaded home requires that recorded pickup position (within 50 counts) and acknowledged grip. It waits
until the valve has been open for 0.3 seconds, homes the lift with the native top-switch sequence, and
checks stopped motors and top clearance. Sample height is pickup position minus
SampleBottom minus the live home offset, matching the VB6 calculation. It remains
per specimen; the accepted baseline motor configuration is not changed.

Returning from an acquisition pose raises to zero at the fast lift tier only above
a verified empty XY location with grip acknowledged and fields verified off. After
the table returns to the original slot, supported dropoff uses the measured height
in the XY target `SampleBottom + 0.9 * height` with one slow move, as VB6 does. That
target is below first contact, so a rigid specimen stops the lift early. The specimen counts
as supported from 150 counts below the target up to 200 counts (2.1 mm) above the height where
the pickup touched it, or 150 counts above the target if that is higher. A lift that stops
higher keeps its grip and fails the stage. Fresh position, switch, stationary-axis and
original-slot checks qualify that support pose.

After the coordinator obtains acknowledged valve OFF while retaining pump power,
lift clearance requires the same original support pose. It waits until the
valve has been closed for the accepted dropoff delay, moves to zero at the medium tier, then verifies top
switch, position and stopped motors. It leaves the pump owned and the outer queue
pending; it is not terminal queue cleanup.

Both waits count from the acknowledged valve command, as in VB6, so the checks made after it
are part of the wait. If the valve time is unknown, the full wait applies.

Each phase that moves the lift ends with a stop check of all four motors. The grip check and the
next lift phase then recheck the lift only, and reuse the other three axes from that check. This
needs an unchanged motor connection, no table or lift phase in between and a check under
3 s old; otherwise all four are read again. The record gives the age as
`other_axes_checked_s_ago`.

Each failure independently stops all four motors, preserves failed acknowledgements
and leaves the original stage pending. No lift error path changes vacuum outputs.
Failures during loaded phases preserve commanded grip; failures after an acknowledged
release preserve pump ownership without pretending grip is still ON. Cancellation
during settling does not start the next motion. Field-off proof, live XY reference,
vacuum/pressure acceptance and physical specimen support remain the coordinator's
independent requirements; commanded poses do not prove laboratory acceptance.

Tests use actual native routed motor/vacuum clients with injected serial contact,
top-offset, switch and register responses. They compose pickup, grip, home, empty-hole
positioning, acquisition pose, return, supported dropoff, valve release and clearance.
They verify dynamic height, identity persistence, before-I/O journaling, wrong-slot
and unsafe-phase rejection, delays, cancellation, publication failure, corrupt history
and no replay. The acquisition pose is injected; these tests do not qualify real
measurements, grip or sample transfer. No physical instruments are actuated.

The native backend now offers `bind_specimen_geometry` to propagate verified measured
height into bracketed SQUID/AF/ARM/IRM/RRM/susceptibility plans without changing the
station calibration. See `queue-specimen-geometry.md` for its profile and claim gates.
Still wire these phases and geometry binding into the automatic queue coordinator and measurement worker,
establish/verify the live XY reference, restore operator tray inversion and per-file
orientation, and implement original-panel stop/field/support recovery and terminal
vacuum release. Automatic live startup remains gated until that integration and
physical/scientific station acceptance are complete.
