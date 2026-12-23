# Monday 14 December 2026 · 2G vacuum, motion and tray NRM

**Bench only. The saved profiles are unsafe for a live tray.** Start with SQUID status alone.
Each test below requires the preceding checks for that subsystem. Mark a blocked test and
stop that branch. No automatic loading until **all** gates pass. No AF, IRM, ARM or spin treatments.

Use the [acceptance procedure](rapid_hardware_acceptance_procedure_2026-08-29.md) §§1–8, 13,
the [checklists](hardware_acceptance_checklists_2026-07-15.md) and the
[command trace and known gaps](monday-nrm-command-trace-2026-12-14.md).

## 1. Before connecting anything

1. Name the operator and observer. Locate and check the station emergency stop under the
   lab procedure. Agree who stops the test. Clear people, tools and loose samples from travel.
   Confirm the rod is empty and supported at known clearance. Keep motion power off for SQUID.
   Stop on unknown position, support, wiring, active output or recovery banner.
2. Verify the actual build includes the reviewed changes. This worktree has source changes only.
   Close competing tools including VB6, VRM Logger, serial consoles and other RAPID instances
   after their operators confirm idle. Never take a port away from a running experiment.
3. In Windows **Device Manager → Ports (COM & LPT) → Properties → Details → Hardware Ids**
   and **Driver**, match physical labels, adapter IDs, serials and drivers to this inventory.
   Record ownership. Stop on a mismatch or shared owner. Do not scan by sending commands.

   The ports changed on 15 December: X COM4, Y COM5, lift COM6, turning COM7, SQUID COM3.
   See the [first-run sheet](nrm-first-run.md).

   | Device | Expected routing |
   |---|---|
   | 2G SQUID | COM1, 1200 N,8,1 |
   | QuickSilver X / Y / lift / turn | COM3 / COM4 / COM5 / COM6 respectively, **each @16**, 57600 N,8,2 |
   | Vacuum | No COM port. MCC board 0, AUX port 1, pump bit 5, rod valve bit 6 |
   | Other | COM7 bridge off. Confirm ADwin 1 and MCC 0 shutdown wiring separately. |

4. With outputs isolated, verify acceptance P1–P7 or record existing signed results.
   In RAPID **Settings → General**, keep **Start in No-Comm mode** checked for rehearsal.
   Use a named operator, fresh writable data and backup folders separate from VB6, and
   **Save Settings**. Require simulated labels and `SIMULATED/SIMULATION.txt`.
   Verify the disconnected hardware test blocks with no simulated fallback.
5. **Owner's offline checklist (12 December decisions).** The saved profile has COM1
   twice, SQUID at 9600, no motor map and zero lift targets. Keep the INI private.

   - [ ] In RAPID **Settings → Import VB6 INI…**, review the approved station file.
     Check the XY motor map, controller calibration, empty 46, lift targets and signed
     axis factors against the trace. Use Settings or the INI for these. Mapper cannot
     set them. Verify blank vacuum port, both MCC lines, 1×, settling and folders.
     Disable automatic pump start, idle SQUID watch, motion capture and susceptibility.
     Recheck No-Comm, **Save Settings**, then close RAPID.
   - [ ] From the reviewed source root run
     `python RapidPy/com_port_mapper/main.py --tray-ports` with the RAPID environment.
     Require **Offline 2G tray ports**. The normal Mapper shortcut automatically probes
     devices. Avoid it here. Compare the Windows list with the physical inventory above.
   - [ ] Set SQUID COM1 and X/Y/Lift/Turn COM3/4/5/6 respectively. **Save tray ports**
     sets SQUID 1200 N,8,1 and all four QuickSilver axes @16, 57600 N,8,2.
     Resolve any duplicate warning first. The check includes enabled vacuum and
     susceptibility ports. It cannot verify device identity or detect another open client.
     Reopen offline to verify the saved values. Standalone diagnostic profiles are separate.
   - [ ] With RAPID closed, the owner can merge these keys into the **existing**
     `vacuum` object in the active RAPID JSON profile. Replace the placeholder with
     the actual approver's name. Keep the existing MCC bindings and threshold 20.

     ```json
     {
       "output_only_approved": true,
       "output_only_approver": "<actual approver name>",
       "output_only_date": "2026-12-12"
     }
     ```

     Approval defaults off. Both MCC bits must read back correctly. This gives no
     pressure or grip measurement. Require **Vacuum has no grip sensor - watch the first pickups**.
   - [ ] Confirm the shared relay file in the ADwin tester against actual wiring.
     For this NRM-only route require both pulse axes disabled, `pulse_irm.relay_board=-1`,
     no IRM bit in confirmed wiring and the supply physically off or disconnected.
     Verify AF and ARM shutdown independently. Stop on any discrepancy.
6. For each test use the §1 record with UTC times, operator, machine, build and config hash,
   expected result, device identity, verbatim commands/replies, observed result, file paths,
   verdict and signature. Save screenshots and logs in a dated bench folder. Use approved
   passive logging when a panel does not export a transcript. Never open a second COM client.

## 2. SQUID first, motors unpowered

* Use a reviewed SQUID-only Hardware profile as in §13. Leave changer and vacuum serial
  ports blank. Confirm COM1/1200 before opening **Diagnostics → SQUID Comm**.
  Changing a combo does not retarget an open handle. Save settings and restart between profiles.
* Select **Read range**, X, then **Run SQUID Diagnostic**. Repeat Y and Z.
  Expect the accepted range on each physical axis and no motion. Do not run the default
  **Initialize all axes**. Stop for wrong range, timeout, stale or malformed replies.
  Save the status and replies. Perform the disconnected R2 check only with the instrument
  safely isolated and the owner's approval. A real error is required.
* **Read count** and **Read DVM** each latch one component. **Test Connection** takes
  an XYZ baseline. Neither performs the full §13 reset. Require an approved stationary
  `ACLP ARC`, 2.5 s wait, `ALC ALD XSC XSD YSC YSD ZSC ZSD` trace before acceptance.
  This dialog has no single exact reset/read action. If unavailable, record §13 blocked.
* For stability use **Live Stream… → Start** with XYZ, counter every 1 sample, 100/120 ms
  holds. Collect at least 100 complete stationary observations. **Stop → Save CSV…**.
  Inspect separate count/DVM columns and per-axis spread in instrument units. Require
  spread well below 0.02 and no count jumps or gaps. Save CSV and range/one-count evidence.
  A stream alone cannot certify the reset test. Stop the stream, close the dialog and
  exit RAPID to release retained clients. Confirm COM1 is free.

## 3. Empty lift, then empty XY

Normal motor **Connect** or **On** sends an ACK-delay setup broadcast. It is not read-only.
Complete independent identity checks first. If strictly read-only R1 is outstanding, use
the approved status-only method or stop. A fresh start can also recover an owned operation.

1. **Up/Down Control → Browse → Reload** the approved INI. The saved path points to
   another checkout and the motor port was blank. Verify @16, COM5, negative downward,
   961 counts/cm, top 0, sample bottom −5000, zero −50000, measurement −97500,
   repeatable limit −120000 and floor −148955. Leave SQUID and vacuum disconnected.
   **Motor → Connect** should show stable live counts and the true top switch state.
   Save the settings view, switch and counts. Stop if physical position disagrees.
2. With empty clearance confirmed, **Home To Top** should finish with bit 4 set and
   counts near zero. Set the approved low **Z velocity** and **Raw target** to the
   smallest approved negative displacement from verified zero. Press **Go Target** once.
   Verify sign, travel and stopped readback independently. **Home To Top** again.
   Only after that pass, test each approved empty zero and measurement target separately
   and return home. Save requested/actual counts and timings. Stop on overshoot, stall,
   wrong switch or any bounds warning. Never override one. **Disconnect** and close.
3. **Changer XY Control → Connections & Safety** currently has **Disable Up/Down**
   checked and wrong saved ports. Uncheck it. Set X COM3, Y COM4, Z COM5.
   **Browse → Reload Settings** and compare the cup map. Use **On** for Z, X and Y
   in turn. **Read Position → Read Switches** should agree with the physical stage.
   Require Z top and stopped near zero. X load/center are bits 4/5, Y 5/6, active low.
   Save all counts and switches. Stop if opposing limits both assert or Z is missing.
4. From a known clear position use **Jog step** 100 counts only if that minimum is approved.
   Set approved low **XY velocity**. Click one **X−** or **X+** away from the active limit,
   verify and return, then repeat for Y. No automatic end-limit stop on ordinary jogs.
   After dry travel approval use **Home XY**, then **Move To Cup** for adjacent empty
   test cups and 46, then **Load**. Expect both reference edges, unique positions
   within 0.02 hole and no loss of Z clearance. Stop for drift, wrong direction or noise.
   Save positions, switch transitions and timings. Use **Off** and close.

## 4. Turning alone

* **DC Motor Control** standalone is a configuration check only. Confirm the address badge
  and leave **Connect** untouched. Turning is hard-coded @2 on a shared port here.
  Save the mismatch. Changing COM alone cannot fix it.
* With imported routing verified, use **RAPID → Diagnostics → DC Motors**.
  Select **Active Axis → Turning**, **Connect**, inspect stopped encoder and velocity.
  Confirm COM6 @16, empty lift at top, physical angular zero and free rotation.
  Set **Target Position** to the current count plus the smallest approved increment
  at approved low **Velocity**. **Move Axis** once, verify and return to the original count.
  Stop on unexpected axis, sign, travel or nonzero stopped velocity.
* After direction approval check 0/90/180/270/360 against marks and encoder, within 5°.
  Save each reading. Direct moves use absolute counts and do not relabel 360°.
  Restore verified physical and encoder zero under the station procedure before the queue.
  Never use **Spin Turning Motor**. **Disconnect** and close.

## 5. Vacuum only, empty rod

* The **Up/Down Control → Vacuum** row is serial only. Leave it disconnected.
  Never substitute COM1. In RAPID Hardware mode with the imported map, use
  **Diagnostics → Read Configured DAQ Channel…** for `DO-0-CH5` and `DO-0-CH6`.
  Record both levels and physical pump/valve state. Expect both off. Stop if uncertain.
* RAPID **Diagnostics → Vacuum → Release / all vacuum outputs OFF** checks valve then
  pump low. It has no manual MCC ON button. The USB-234 output tester is not a station
  vacuum control. If no independently qualified ON path exists, **stop before loading**.
* Only if the lab already accepts the legacy MCC path, close RAPID and use VB6
  **Vacuum / Cooling → Vacuum Motor On → Vacuum Connect On** with no specimen.
  Verify pump operation and suction independently. **Vacuum Connect Off → Vacuum Motor Off**.
  Confirm release and quiet pump before closing VB6. Recheck OFF levels in RAPID.
  Save gauge/readback, timing and transcript. Stop on leaks, weak grip, reversed action,
  missing feedback or failure to release. Closing the legacy form does not prove OFF.

## 6. One reference manually

* Require the lab's approved fixed mount, a valid matching Up holder correction, an
  independently secured expendable reference and clear travel over empty 46. Check the
  manual height (sample top minus bottom) against the fixture before any movement.
  Manual motion uses that fixed height. It does not measure a fresh blank or manage
  pickup, MCC grip or XY clearance. If any prerequisite is missing, mark manual NRM
  blocked. Never start it with a loose specimen.
* With the field shutdown path approved, select only **Sequence → Measure and AF
  demagnetize NRM**, leave **along all three axes** unchecked and use **Generate Step List**.
  Require precisely one step, `NRM`. **Sample Queue → 2 Changer List → Pick from a file → Load File…**,
  select the reference, **Select**, enter its reserved position and confirm the ID.
  This also creates a queue row. Do not click 4 Start changer.
* Use **Live Measure → Start / Resume** once. Expect two zeros around four orientations,
  no treatment, and one accepted NRM. Stop on wrong identity, drift, motion or holder
  error. Save the bundle below and compare against the reference. Cleanup can clear
  ARM/AF and halt axes. The zero reading position is down the bore. Do not assume top
  or attempt XY travel. Use the approved fixture recovery procedure to verify top,
  unload, close and check the station. Export and remove the manual row before queueing.

## 7. Supervised pickup, two rows, then the tray

**Hold here** until the owner signs off on M1–M9, zero stability, discontinuity rejection,
ten stable blank blocks and reference comparison (§§5–8). Use the approved qualification
setup for fault tests, never an improvised obstruction or a specimen at risk.
Also require a verified empty 46, a dummy pickup/return, continuous observation of
grip and release, and the §1 approvals and field checks. The operator must be present.

1. Use a fresh test ID and one expendable specimen for the first automatic pickup.
   Manually seat it in the registered cup only when prompted in step 3.
2. In **Sample Queue → 2 Changer List → Add one sample**, enter the integer cup, unique test ID, sample set
   and explicit **Treatment sequence** `NRM`. Choose **Up**, no Down pass, **AvgSteps** 1.
   Use a reviewed index for reference metadata. Choose **Ascending**, **Reload Position →
   Leave at end**, **Final Position → Return to start**. **Export** the reviewed queue.
3. Load the tray first. Check every cup, orientation and empty 46. The glass tube is empty,
   the tray secured and hands clear. Then **4 Start changer**, and answer **Yes** only after
   inspection. RAPID homes, centers and measures without asking again.
   Confirm **the pulse IRM supply is off / disconnected** only after checking it.
   The answer defaults to No on every start, including reruns. Decline if unsure.
   Expect ARM and AF cutoff with relay readback, pump on with valve closed, lift
   and XY reference. Watch the first pickups directly. Expect a blank at 46, pickup,
   return above 46, two zeros bracketing four turns, original cup return and release.
   Stop for slip, collision risk, wrong cup, rejected blank, bad drift or missing files.
4. Require Done, corner park, lift top, turn zero, pump and valve off and no recovery banner.
   Compare the reference moment, direction, drift and scatter to the signed reference.
   Save `holder_correction.json`, queue journal/events, raw blocks, queue export and the
   specimen folder including the specimen file, `.rmg`, `measurements.txt`, `specimens.txt`,
   `communication.tsv`, `provenance.json`, `workflow_summary.json` and `artifact_index.json`.
   Require matching IDs, one NRM, no abort/error, complete hashes and no simulated flag.
   Match `pulse_irm_confirmation` in both JSON reports to the journal's
   `plan.startup` entry, including operator, UTC time, config hash and queue run ID.
5. Only after review, repeat with two new IDs in adjacent approved cups. Watch the handoff
   and verify two distinct complete folders. Then repeat for the mapped tray with new IDs.
   Keep 46 empty. **Repeat (weak samples)** adds a blank every eight rows. Reconcile
   every physical cup, row, publication and backup before sign-off.

## If something goes wrong

* For imminent danger use the station emergency procedure immediately. Keep clear.
  **Halt** in Sample Queue, **Halt Run** in Live Measure, **Stop Active Motion** in
  integrated DC Motors, **Stop Scan** for an Up/Down scan, **Stop** for SQUID streaming.
  Pause can retain a loaded rod. A software request or closing a window cannot guarantee
  an immediate stop. Do not release vacuum on an unsupported sample.
* Save time, sample, cup, counts, outputs, banner, errors, transcript and staging files.
  Do not restart blindly. Check the original owner's banner. Standalone motor apps try
  their own recovery once at startup and verify stop on close. **Recover now** retries
  on the original wiring. Up/Down **Recover: Verify Stopped In Place** is lift-only.
  **Recover Held Vacuum / Lift Outputs** can release a serial hold after lift stop.
  RAPID DC Motors uses **Recover: Verify Stopped**. These checks do not home the stage.
* RAPID owns queue faults. Wait for workers. **Diagnostics → Recover Interrupted Queue**
  checks eligible cutoff/stop stages. After independent specimen support, empty rod and
  clear area, use **Shut Down Interrupted Queue…** for the original shutdown.
  **Retry Queue Shutdown** is for a failed final close/publication. Manual MCC OFF requires
  independent support and does not clear the queue. Stop and call the owner if unresolved.
* After verified shutdown and evidence review, **Rerun Failed** resets Error rows.
  For Interrupted choose **Run again**, **Skip** or **Abort** in the yellow note.
  Verify pending IDs before **4 Start changer**. A rerun starts the row
  over. Never repeat an already published measurement without review.
