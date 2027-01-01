# RAPID tray NRM command and readiness review

Source review and guarded tests updated 12 December 2026 for the [Monday bench plan](monday-nrm-bench-plan-2026-12-14.md).
This is a command inventory for reviewing transcripts. Never send these strings by hand.
The port map is the legacy configuration. Only the reported ADwin/AF work has physical evidence here.
No station settings were saved, devices opened or executables built.

## What the operator would get today

* [AppConfig](../RapidPy/rapid_main/rapid_main/config.py) reads an explicit path, otherwise
  `RAPID_CONFIG`, otherwise `%USERPROFILE%\.rapid\config.json`. Missing or corrupt input can
  silently give defaults. The environment override was unset. The saved file has NoComm on,
  no data, sample or backup folder, zero lift coordinates, empty motor bindings and no XY map.
  SQUID is COM1 at **9600**, four samples, 1.5 s settle and unity axis factors. Vacuum is
  **also COM1** at 9600 with no MCC map. Do not simply switch to Hardware.
  After offline INI import, [COM Port Mapper](../RapidPy/com_port_mapper/README.md)
  with `--tray-ports` edits the RAPID XY profile without probing. It checks for duplicate
  tray ports and sets fixed SQUID and motor rates. The normal scanner actively probes.
* [Settings → Import VB6 INI](../RapidPy/rapid_main/rapid_main/legacy_ini.py) merges into the current profile.
  It is not a live link. A read-only in-memory import of `VB6/settings/Paleomag_v3.INI`
  gave the values below. Never attach the INI, full settings or credentials to evidence.
  [Station data](../RapidPy/rapidpy_common/paths.py) uses `RAPID_STATION_DATA_DIR` or
  `%LOCALAPPDATA%\RAPID` on this PC. The station directory listing was denied. The
  [shared wiring loader](../RapidPy/rapidpy_common/relay_wiring.py) returned an **unconfirmed**
  mapping here. Verify the operator's `station\relay_wiring.json` against the rewiring record.
  Do not infer confirmation from the INI or yesterday's verified diagnostic.
* [Up/Down](../RapidPy/updown_control/updown_control/app.py) uses
  `%USERPROFILE%\.rapidpy_updown_settings.json`. Ports were blank, saved bounds −101363 to 0,
  velocity 1922000, INI from another worktree. [Changer XY](../RapidPy/changer_xy_control/changer_xy_control/app.py)
  uses `%USERPROFILE%\.rapidpy_changer_xy_control.json`. Its INI points at the main checkout,
  **X/Y/Z are COM4/5/6 and Disable Up/Down is checked**. Both referenced INIs gave the same
  relevant imported motor and vacuum map as this worktree. COM selections are separate.
  With no saved override, source uses the repo INI. Frozen apps look under station data
  in `updown_control` or `changer_xy_control` for `Paleomag_v3.INI`. Verify the displayed path.
* [Standalone DC](../RapidPy/dc_motor_control/dc_motor_control/app.py) starts at COM4 with
  one serial client and addresses X=1, Turning=2, Up/Down=3, Y=4. Telemetry polls the
  selected axis. The integrated **Diagnostics → DC Motors** uses imported routing.
  Standalone multi-axis operation and turning are blocked on this station pending a routing change.
* [Safety](hardware-safety-persistence.md) is separate at `%USERPROFILE%\.rapid\hardware_safety.json`.
  Last observed status was verified for an AF diagnostic. This gives no current grip, position
  or zero-field proof. Never change `RAPID_SAFETY_STATE`, remove the journal or edit its history.

## From rows to a native session

[Sample Queue](../RapidPy/rapid_main/rapid_main/panels/sample_queue.py) skips Done, Skipped and Aborted.
Resolve Interrupted and Up Captured first. Error rows can run again, so reconcile publications
before **Run Queue**. Use integer cup numbers because the parser takes the first digit group.
[Preparation](../RapidPy/rapid_main/rapid_main/queue_preparation.py) resolves row labels or
the [sequence](../RapidPy/rapid_main/rapid_main/panels/sequence.py), validates names, output and
source index identity. For scientific metadata use reviewed absolute SAM/CSV paths and exact specimen IDs.
The [compiler](../RapidPy/rapid_main/rapid_main/queue_compiler.py) orders by slot. For one Up pass
it emits Holder, Meas per row, optional Holder every eight rows and optional reload/final Goto.
Both return options together can request two parks. Holder takes the largest row AvgSteps.
Both Sides adds InitUp, operator Flip, another blank and the Down pass. This is distinct
from the four turns within every block. No flip, SUSC or field label is needed here.

[MainWindow](../RapidPy/rapid_main/rapid_main/app.py) checks ownership, pending operations,
table mode, slot range and coordinates. It reserves measurement, changer, AF, vacuum, SQUID
and susceptibility, asks for the empty rod and records operator, plan and run ID.
[Startup](../RapidPy/rapid_main/rapid_main/queue_startup.py) validates the lift positions,
empty XY target, native 57600 routing, separate serial circuits, field and vacuum lines,
original closed transports and pressure policy. Journal ownership precedes hardware I/O.
Stage claims, original profiles and linked events persist across worker handoffs.
SQUID connection is deferred until acquisition. Startup success alone cannot prove it works.

## Hardware dictionary for this profile

| Endpoint | Settings and commands |
|---|---|
| QuickSilver X COM3, Y COM4, Z COM5, turn COM6 | `motor_station.ports` and `.addresses` for `changer_x/changer_y/updown/turning`, each **@16**. `.baud=57600`, N,8,2, 0.35 s serial timeout. Each normal open asserts DTR/RTS, resets buffers and writes broadcast `@255 173 416` for ACK delay. No identity handshake. |
| Motor queries and proofs | Prefix each following opcode with the routed address. `0` poll, `1 65535` clear poll, `20` status, `12 1` position, `3 0` stop, `2` halt on failed stop or cancellation. Two `12 1 7` reads 50 ms apart must give identical positions and zero velocity. Diagnostic telemetry also uses `12 0 1 6 7` and optional `12 9`. |
| All moves | `134 target acceleration velocity stop_enable stop_condition` absolute, `135` relative, after poll/clear. Normal moves use 0/0. Position polls every 50 ms, nominal 120 s stop wait, then stop and reread. Position stability alone can indicate a stall. Check target and independent stop evidence. `145` zeros, relabel can repeat `145`, `11 10 -position`, `165 1802` and reread up to 20 times. |
| XY | `motor_station.use_xy_table=true`, `xy_home=[-3,-2]`, `xy_positions` 1–100, `hole_slot=46` at [0,39]. All 100 targets round-tripped uniquely in software. `motor_station.controller` slot_min/max 1/100, one_step −1010.1010101, changer_speed 10000000, fixed acceleration 483184. XY uses both coordinates, tolerance 0.02 × absolute step per axis. |
| Z | `motion.zero_pos/meas_pos/sample_top/sample_bottom` = −50000/−97500/−2000/−5000. Controller lift_speed_slow/normal/fast 25000000/35000000/35000000, lift_acceleration 50000. `motor_station.lift_counts_per_cm=961`, lift_min_counts −120000, lift_floor_counts −148955. These last two values are **not** general queue travel interlocks. |
| Turn | Controller turning_motor_full_rotation −8000, turning_motor_1rps 16000000, turner_speed 3000000, acceleration 4831 at this speed. Absolute targets 0, +2000, +4000, +6000, +8000, modulo tolerance 5°. No spin. Verify physical zero first. |
| Vacuum | `vacuum.enabled`, blank `port` from COMPortVacuum=−1, `mcc_outputs` pump [0,1,5], valve [0,1,6]. Every change writes then reads the same bit. True commands ON. No serial commands on this map. CH7 VacuumToggleB is not used by this path or VB6 frmVacuum's valve routine. Confirm its disposition. With no pressure sensor, keep `warn_threshold=20`. Startup requires `vacuum.output_only_approved=true`, `output_only_approver`, `output_only_date` (see plan §1) and both MCC bindings. The stage records approval and checks both outputs. A mismatch blocks progress. Observe grip directly. |
| SQUID | `squid.port=COM1`, baud 1200 N,8,1, range_label 1×, settle_time 1 s after import, 1 s serial read/write timeout. `calibration.cal_x/cal_y/cal_z` 2.2792/−2.294/1.6717, range_factor 1e−5. Verify with a reference. Leave motion_capture_enabled off. |

Protocol sources include [motor transport](../RapidPy/rapidpy_common/hardware.py),
[routing](../RapidPy/rapidpy_common/motor_routing.py), [stop proof](../RapidPy/rapidpy_common/motor_diagnostic_safety.py),
[MCC](../RapidPy/rapid_main/rapid_main/dac.py) and [vacuum](../RapidPy/rapid_main/rapid_main/queue_vacuum.py).

### Field shutdown is mandatory even for NRM

[QueueFieldOutputs](../RapidPy/rapid_main/rapid_main/queue_field_outputs.py) repeats these actions
at startup, park/confirmation, blank, load, return and terminal checks. No demagnetization,
charging, firing, bias application or AF ramp is requested. A run still writes field hardware.

1. [ARM](../RapidPy/rapid_main/rapid_main/arm_bias.py) on MCC `irm_arm.arm_board` 0 writes
   arm_dac_channel 0 to zero with arm_voltage_range, waits 0.5 s, sets arm_digital_port 1
   arm_gate_bit 0 high and reads it back.
2. [ADwin](../RapidPy/rapidpy_common/adwin_af.py) on `af_demag.board` 1 reads
   `Get_Par(-100+n)` for processes 1–10, stops running processes, rereads and zeros DACs 1 and 2.
   Relay clearing waits for discharge. No reboot. Optional `cooler_enabled` drives and checks
   `cooler_output` [0,1,2] at run start/stop. Import leaves it disabled.
3. When required, [pulse cutoff](../RapidPy/rapid_main/rapid_main/pulse_circuit.py) uses `pulse_irm` board 0,
   voltage_range 100, dac_channel 1 zero, digital_port 1 fire_bit 1 high, trim_bit 3 per
   trim_on_high (false), capacitor_adc_channel 0 divided by feedback_v_per_capacitor_v 0.01998.
   Three stable readings ≤ discharged_max_v 10, poll_s 0.1, discharge_timeout_s 30.
   After successful cutoff, set/read ADwin digital word zero and reverify AF including relays.
4. **Monday NRM-only exception.** With both pulse axes disabled, relay board −1 and
   confirmed shared wiring containing no IRM role, the [backend](../RapidPy/rapid_main/rapid_main/hardware_contracts.py)
   can omit step 3 for explicit NRM-only measurements. The supported labels are
   `NRM`, `NRM-X`, `NRM-Y` and `NRM-Z`. Monday uses only `NRM`. Any field step, unknown label,
   pulse enablement or IRM wiring still requires native cutoff. Before journal creation
   a named operator must confirm the supply is off / disconnected. Default No, no
   headless fallback, fresh confirmation for every queue. ARM, AF zeroing and final
   ADwin relay clear/readback still run. Expect no capacitor reads or discharge claim.
   The journal's `plan.startup.pulse_irm_confirmation` and both specimen reports
   record operator, UTC time, config hash, queue run ID and reason
   `NRM-only, pulse IRM disabled`. The fixed field profile binds this confirmation
   to its original queue through shutdown and recovery.

## What moves, what is saved, and when

1. Stop and prove all axes. Command valve OFF then pump ON. Check Z bit 4 active high.
   If clear, empty home uses target −2 × meas_pos, stop −1/1. Verify switch, zero and
   recheck within 150 counts. [XY reference](../RapidPy/rapid_main/rapid_main/queue_xy_reference.py)
   sweeps negative then positive with relative travel bounded by xy_neg/pos_homing_distance
   (defaults ±30000000), 120 s overall. Active-low X bits 4/5 and Y bits 5/6 use
   stop selectors −1/−2 and −2/−3 respectively, condition 0. Zero both, verify home.
   [Park](../RapidPy/rapid_main/rapid_main/queue_operator.py) seeks negative edges
   up to 3000000 counts. Load only at the prompt. Confirming rechecks the corner.
2. [Table transfers](../RapidPy/rapid_main/rapid_main/queue_table_motion.py) verify stopped axes,
   Z bit 4 and |Z| ≤ 500 before and after XY. Start X then Y, wait both, verify slot.
   Ordinary traverses have no switch stop argument or continuous lift check.
   Holder moves over empty 46, pump on, valve off, height zero, Up. No pickup.
   With `susceptibility.enabled` true, even Holder would run a bridge cycle. Keep it false.
3. [Load](../RapidPy/rapid_main/rapid_main/queue_transfer_coordinator.py) goes to the original cup.
   [Pickup](../RapidPy/rapid_main/rapid_main/queue_lift_transfer.py) writes Z `149 8960 8960 8960 8960`
   (pickup_torque_throttle 0.7 × updown_torque_factor 40%, updown_max_torque 32000).
   Move slowly toward bottom, wait 1 s, read, zero/relabel, require top clear and positive
   apparent height. No distinct contact sensor or explicit torque restore in this routine.
   Reassert pump ON, valve ON, wait 0.3 s. Home loaded, retaining switch stop on the slow retry.
   Height = pickup count − bottom − pre-zero top count. Require 0 < height ≤ 5000.
   Move above 46. Check actual grip independently. A slip or obstruction can mimic contact.
4. [Acquisition](../RapidPy/rapid_main/rapid_main/queue_acquisition.py) verifies four stopped axes
   and the empty hole before and after. For each [block](../RapidPy/rapid_main/rapid_main/acquisition.py)
   use floor(base + height/2) for both Z targets. Turn 0°, Z fast to zero.
   Set `ACR1` (holder forced 1, specimen 1/T/H/E, F uses ACSE then ACR1), `ACLP`, `ARC`,
   wait 2.5 s. Take zero-before. Z slow to measurement, turn 0°, wait 2.5 s, read at
   0/90/180/270°. Z slow to zero, turn 360°, wrap/relabel as zero and take zero-after.
   Each observation uses `ALC`, 100 ms, `ALD`, 120 ms, `XSC XSD YSC YSD ZSC ZSD` in order
   and Z readback. Extra settle precedes latches except zero-before. Validate six observations,
   identity, raw components, timing and drift. [Transport](../RapidPy/rapid_main/rapid_main/squid_transport.py)
   allows one whole-block retry after return to 0°/zero, clear/reset and backoff.
   Flux recovery returns to 0°/zero if needed, repeats clear/reset and waits 2.5 s before a fresh block
   (two retries). After a third rejection the last specimen block is kept as in VB6, with a warning
   and `blocks_kept_after_rejection` in the run record. A rejected holder block is never kept. Verify scaling before other ranges,
   since the raw transport defaults to range_value 1.
5. [Reduction](../RapidPy/rapid_main/rapid_main/magnetometer.py) combines −DVM − count × range,
   subtracts the interpolated zeros and corresponding blank vectors, rotates into holder
   coordinates, averages and scales. [Blank service](../RapidPy/rapid_main/rapid_main/holder_measurement.py)
   subtracts no prior blank and atomically installs a validated collection in
   `general.data_dir/holder_correction.json` before blank return to top. Check both outcomes.
6. [Worker](../RapidPy/rapid_main/rapid_main/measurement_worker.py) stages accepted steps.
   Return with grip, lift fast to 0, XY to original cup, lower slowly to
   round(bottom + 0.9 × height), verify support within 150 counts. Valve OFF, pump ON,
   wait `vacuum.dropoff_delay_s` (2 s), lift normal to 0 and verify. Only then commit
   the [bundle](../RapidPy/rapid_main/rapid_main/io/measurement_bundle.py), finish diagnostics
   and index, settle the worker, mark Done and advance. Check all files in the bench plan.
   The [output path](../RapidPy/rapid_main/rapid_main/specimen_paths.py) is the specimen name
   under `general.data_dir` (fallback `%USERPROFILE%\RAPID_data`). Indexed rows add an
   index-stem and path-hash folder above the specimen. NoComm adds `SIMULATED` below it.
   A blank data directory leaves the default holder store memory-only. A configured backup
   runs separately, so check its completion before removing local evidence.
7. Final Goto parks only if requested. [Terminal](../RapidPy/rapid_main/rapid_main/queue_terminal.py)
   checks clearance, cutoff, valve and pump OFF, closes original transports and verifies
   journal completion. Halt is cooperative. Serial waits, sleeps, DLLs and worker teardown
   can delay it. A pending acquisition/transfer can intentionally retain grip and ownership.
   [Restart](../RapidPy/rapid_main/rapid_main/queue_restart.py) contains eligible stages,
   never blindly replays them. Some stage boundaries still require station intervention.

## Software evidence

[Eight-row regression](../RapidPy/rapid_main/tests/test_queue_nrm_tray.py) uses the real queue
panel offscreen, offline profile, NoComm backend and worker. It holds the fourth read,
halts, checks for abort without publication, retries rows 4–8 and verifies eight unique
Done rows, one NRM each and indexed SHA-256 values. Temporary output is removed on exit.
The companion eight-row test uses injected native transports for ARM, AF, MCC
readback, pickup, return and shutdown. It checks the journal confirmation against
simulated measurement reports. Neither test qualifies physical hardware.
The [digital twin](design/digital-twin.md) observes events. NoComm produces synthetic
vectors and simulates queue commands. It does not exercise native cutoff, physical transfer,
grip, pressure, bracketed SQUID science or live crash recovery. Separate injected tests
cover those software boundaries. No production or physical acceptance follows from these tests.

Reproduce from the worktree root using the guarded offscreen runner. Do not use the hardware flag.

```powershell
& E:\Github\RAPID\.venv\Scripts\python.exe tools\test_rapid_main.py --pattern test_queue_nrm_tray.py
```
