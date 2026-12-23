# MainWindow native queue lifetime

Hardware-mode QueueHardwareBackend queues now use the native startup, measured
transfer, blank-holder and terminal services. MainWindow reserves measurement,
changer, AF/field, vacuum, SQUID and susceptibility resources for the whole run.
The ownership manager reserves the group atomically; conflicts leave existing
ownership intact, and releasing a group twice cannot consume another reservation.

The named operator confirms, before preparation, an empty control rod. On an XY
table the same question covers the loaded tray, the empty cup and clear hands. The durable
parent queue then captures commands, samples, table options and explicit per-file
initial orientations. Startup runs in the original queue command worker.

On an XY table the first command follows verified homing directly, as in VB6. The
tray confirmation is published against the verified homing record (both positive
limit edges, valve OFF) with fresh field cutoff and four-axis stop/clearance. The
table doesn't visit the loading corner and nothing more is asked. This order has been
tested on simulated hardware only. A chain changer still parks at its origin, and the
operator confirms loading there.

InitUp remains the VB6 preprocessing marker and issues no motor command. Holder
resolves the calibrated empty hole, records a distinct zero-height blank pose,
binds owned acquisition, measures/install its correction, returns the blank rod
to verified clearance and clears that geometry. It never picks up a specimen.
Holder uses VB6's up orientation and restores the previously selected file direction
after its verified clearance. A failed blank acquisition/return retains the bound
geometry and original queue owner.

Meas first uses an owned worker to load the original command slot, specimen and
file identity. It selects the acknowledged direction for that file and binds
measured height before starting MeasurementPanel. Pausing at this handoff leaves
the loaded pose owned; resume starts that same measurement without reloading or
skipping the command. Native preflight composes/validates acquisition without
testing/opening SQUID or issuing instrument commands. Connection/reset/read I/O
belongs to the pending acquisition stage.

Goto parks the native XY table at the loading corner. Flip parks the empty rod,
prompts the operator to reverse the selected file's tray specimens and publishes
fresh confirmation. It never substitutes an automatic 180-degree rod rotation.
Only that file's direction changes. Duplicate confirmation, unknown files,
changed switches, active specimens and unfinished stages cannot authorize a
new direction. Per-file orientations survive in SHA-linked operator evidence.

Diagnostic vacuum ON and diagnostic SQUID test calls are not queue preconditions.
The queue uses its original acknowledged pump/valve state and original acquisition
owner. Reentrant queue leases require that same native backend/session, full group,
matching scientific profiles, a completed startup and a verified/held child stage,
with no live command worker. Other panels/helpers remain blocked.

Terminal cleanup runs after the actual measurement/command worker exits. Only the
original verified queue finish and closed native motor/vacuum/scientific bindings permit OS
and logical group release. Cutoff, acquisition, return, transport/publication failure
or an invalid journal retains ownership. Shutdown stays open for original recovery
instead of repeatedly closing or discarding its unresolved owner.

Injected native DLL/serial and isolated Qt checks cover startup, operator confirmation,
blank acquisition composition, measured slot/file handoff, device conflicts,
pause/resume, original reentrancy, successful terminal release and failed shutdown.
The MainWindow orchestration fixture substitutes the measurement panel's scientific
run and holder command; separate acquisition/holder/worker tests cover those services.
It does not prove a complete physical scientific station run.

Diagnostics now offers Retry Queue Shutdown for the original pending terminal
close/publication. It keeps all six leases while the claimed worker settles
original transports, then applies the existing verified-root/worker-exit release
checks. Active queues and unfinished earlier stages cannot use this action.
Injected Qt regressions cover successful retry without additional field, motion
or vacuum output commands, and rejected active/field-failure retries.

Remaining full-system work includes earlier-stage live and restart queue recovery, complete
per-file step/eligibility and scientific artifact acceptance, optional physically
absent field circuitry, chain-station transfers, remaining VB6 auxiliary tools,
portable rebuilding, performance and physical/scientific station qualification.
No physical instruments were actuated by these checks.

Queue file treatment text now drives its compiled Meas sequence rather than the
global label list. Resolved labels/counts are captured before startup, linked into
the durable plan and verified again at loaded-specimen handoff. The panel passes
these labels to MeasurementWorker before acquiring its worker leases. Same-file
step/orientation conflicts and reviewed routine mismatches block startup. Runtime
step totals preserve the separately loaded sequence; see queue-file-sequences.md
for coverage and the remaining registry/orientation/scientific acceptance work.
