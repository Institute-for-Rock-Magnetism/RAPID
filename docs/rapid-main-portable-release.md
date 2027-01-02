# RapidPy main application: portable pilot release

The Windows pilot includes 17 app launchers and Main Console sharing one runtime.
The glass workspace includes Dashboard, Sample Queue, Sequence, Live Measure,
Settings, and Calibration Center. Its Windows bundle also includes AF Tuner,
Data Viewer, Gaussmeter, XYZ Control (bench-untested), VRM, and Webcam helpers. No separate Python
installation or source checkout is required. Vendor drivers, station settings,
and approved calibration remain necessary for hardware operation.

## Launch and verify

Copy the **entire** `dist/RapidPy` folder, including `_internal`, to the
operator computer. Keep all files together. The signed release archive retains
the folder name `RapidPyMain` for the portable updater. Station installs use the
versioned installer described in the [Windows guide](../installer/README.md).
From a trusted copy of the release, run the bundled
verifier before launching `RapidPyMain.exe`.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Verify-RapidPy.ps1 -RequireFullInventory
```

The verifier checks every packaged file against `build_manifest.json`. It
checks startup and the No-Comm UI with a temporary user profile, temporary
safety journal, and Windows-only PATH. It prints the location of the JSON
report, which records the manifest hash and the startup and UI results.
Use `-EvidenceDirectory` to save the report under a specific directory
outside the package. The temporary profiles go in a short `rv-*` folder under
`%TEMP%`, named in the report as `profile_directory`, so a deep evidence
directory cannot exceed the Windows path limit.

The individual diagnostic entry points are also available.

```powershell
.\RapidPyMainConsole.exe --check-startup
.\RapidPyMainConsole.exe --smoke-test
.\RapidPyMain.exe --tool data_viewer
```

The smoke test uses temporary configuration and INI preferences, forces
No-Communication, constructs all six main panels, imports all six helper entry
points, decodes a generated video clip in Webcam Monitor, verifies a simulated
VRM recording, and reopens RAPID with a restored test settings backup. It prints
the results as JSON.
It uses an isolated configuration and leaves instrument connections untouched.
Startup diagnostics are read-only. Configuration normally
lives in `~/.rapid/config.json`; `RAPID_CONFIG` selects a different file.
Windows preferences and queue recovery state belong to the operator account.
Main-window helper launches use separate bundled processes; VRM retains its
ownership leases and handoff environment.

In No-Communication mode, **Diagnostics → VRM Data Collection** opens the
simulated SQUID. Select **Take Baseline**, **Start Logging**, and **Stop** to
practice the recording workflow. The logger writes each session's CSV and
manifest in its own `SIMULATED` subfolder next to the selected output path.

**View → Webcam Monitor** lists USB cameras by their operating-system device
identity and opens supported RTSP or HTTP(S) streams through Qt Multimedia.
The preview and snapshot button become active on receipt of a usable frame.
**Snapshot** saves a full-resolution PNG to the selected folder. Use
**Disconnect** to release the camera when you finish monitoring.

## Operator workflow

**Instrument**, at the foot of the sidebar, shows a small **XY stage** map and a
small **Z lift** on every page. Click either one to open it full size in its own
pane inside the RAPID window. Drag a pane by its title, resize it from its edges,
and close it with the red button or Esc. RAPID reopens the panes where you left
them. **View → XY Stage** and **View → Z Lift** open the same panes. The stage map
shows which cups hold queued, running, finished and failed samples. The lift labels the
sample tray, turn motor, susceptibility coil, AF coils, and three-axis SQUID.
The gold specimen follows the lift position through the bore. The drawing uses
station landmarks and encoder readings on hardware, and animated practice
motion in No-Communication mode. Vertical distances are schematic. A dash
indicates a value without an encoder reading. The stage map keeps the active
specimen's own cup highlighted while the specimen is in the bore. Manual and
holder measurements have no source cup. The SQUID
readout shows X, Y and Z DVM volts and instrument-axis moment in emu before
holder and background correction. During acquisition the readout follows the
instrument's existing latch cycles. A **Last reading** label means there has
been no recent sample.

**Watch idle** requests occasional readings on the live SQUID when its port is
free. No-Communication mode supplies synthetic readings automatically. Click
**Log baseline** to start a timestamped CSV under **Settings → Data folder →
SQUID baseline**. Click **Stop logging** to finish the file. The log keeps the
sample source, time, mode, volts, and moment. Logging observes the signal
without changing the baseline used for specimen measurements.

**Diagnostics → AF Field Calibration** measures separate curves for the axial
(Z) and transverse coils. Mount and align the 908A probe at the AF coil center,
select its USB serial port and a fixed meter range, and enter the cleared
drive interval. RAPID sweeps the selected interval, verifies outputs off
between points, and records the voltage and signed peak evidence. Review the
table before choosing **Use curve and close RAPID**. Reopen RAPID to use the
accepted curve. Practice sweeps cannot become live calibrations. Live use
requires the station's AF wiring, motor configuration, and coil limits.

**File → Mobile Companion** shares the current instrument motion, original cup,
SQUID volts and moment, baseline status, and open AF calibration dialog with
paired iPhones and iPads. **Allow remote workflow control and baseline logging**
lets the mobile app start or stop the same CSV on the station. AF sweep setup,
start, recovery, and curve acceptance are performed at the desktop.

1. Open Settings. Select No-Communication for practice and set the data folder.
   For supervised hardware testing, import the station INI and review ports,
   geometry, motion positions, enable flags, and calibration.
2. In Sample Queue, add SAM files to the File Registry, fill the Changer List and
   check the Command Queue. Review specimen names, cups, and orientations.
3. Build/load a sequence, inspect its preview, save it, and select a specimen
   or queue. Live treatment plans are validated before ordinary preflight.
4. Measure the holder before specimens. Rejected magnetic blocks or failed
   bridge reads cannot replace the accepted holder correction.
5. Watch Live Measure/Step Monitor. Use Pause/Halt and inspect the safe-return
   result before touching the instrument.
6. Review results in Plots/Data Review. Simulation output stays in `SIMULATED`.
   Use **Open File** in **Data Review** to open a CIT specimen directly or to
   browse the specimens listed in a `.sam` index.
   A `.sam` index opens as soon as one of its specimens has been measured.
   In **Zijderveld**, red circles are the horizontal component and blue
   squares the vertical one. Choose **N–S projection** for east to the
   right or **E–W projection** for north to the right. Positive inclination
   is plotted below zero in both views.
   In **3D view**, drag to turn the plot and scroll to zoom. Its floor and
   walls show the same red and blue plots. **From above**, **Looking N** and
   **Looking W** turn to one of them, and the slider walks through the steps.
   Click a step in any plot or in the table to ring it in all of them.
   Right-click a step to start or end the fit there. Right-click a plot to
   save it as SVG, PDF or 600 dpi PNG.
   Every plot, list and table is a panel. Drag its title to move it, drop it
   on another panel to make tabs, and drag the gaps to resize. **Layout**
   holds ready layouts and brings back hidden panels. Data Review opens
   with the panels as you left them.
   Use **View → Step labels** to show endpoints, label every measured
   treatment step, or hide labels on the directional plots.
   On narrow displays the controls wrap and the panels stack vertically. Scroll
   down to reach the measurement table and specimen list.
   Use **View → Recent steps** to review the latest measurements in the
   directional plots, intensity decay plot, measurement table, and fit range.
   Enter `0` to show all steps, the default. With Auto-watch on, both edges
   of the fit range follow the displayed window unless you select an interior
   step. Susceptibility and Arai plots show their full recorded data.
   Fit angles are independent of the moment scale. A free fit reports the
   direction of the remanence removed between the selected endpoints. An
   origin-anchored fit points from the origin toward the selected readings.
   On the stereonet, enable **CSD contours** to show the angular scatter
   around each reading. Solid arcs are in the lower hemisphere. Dashed arcs
   are in the upper hemisphere. New MagIC measurements carry recorded CSD
   in `dir_csd`.
   Data Review fills blank CSD values from matched RMG readings in verified
   RAPID bundles and archives. When opening one of those bundles through
   **Open MagIC Directory**, Data Review uses verified RMG and CIT records for
   specimen and tilt-corrected directions, respectively. A standalone MagIC
   table shows its recorded direction.
   Run bundles retain scientific outputs, provenance, workflow summaries,
   communication evidence, and a hashed artifact index.
   Saved quicklooks fit the recorded specimen directions. **Live Measure →
   Plots** fits the selected coordinate frame and identifies it in the analysis
   table and exports. Both use the Data Review principal-component calculation
   and report MAD and DANG with the fit.
   For specimens with orientation headers, use **Core**, **Geographic**, or
   **Bedding** to review the corresponding direction. RAPID uses the `.sam`
   magnetic declination when supplied. New CIT rows use moment per volume
   (emu/cm³), while the live moment and MagIC use the measured moment.
   Data Review displays the magnitude stored in a CIT file as recorded.
   MagIC magnitudes are displayed in A·m².
   RMG files include treatment levels in gauss or °C, susceptibility, moment
   components, available uncertainty, and core direction. Sample height is
   included when a queue measured it and the station has an imported `UpDownMotor1cm`.
   In **Data Review**, open the **Susceptibility** tab to review RMG
   readings in measurement order, by recorded AF level, or by temperature.
   The tab appears when the selected specimen has susceptibility readings.
   If publication is interrupted, reopening the original specimen for a run
   checks the journal before acquisition and restores the prior accepted files.
   Unexpected changes leave the journal available for review. A completed
   scientific publication can show diagnostics as pending if RAPID exits while
   completing the workflow summary or transcript.

7. After an error, click the **Error** badge at the top of the window. It says what went wrong and offers **Fix Now…** or **Clear Error** (tested with simulated hardware only). You can also open **Diagnostics > Recover Interrupted Queue**.
   RAPID can retry an interrupted field cutoff, stop and check axes in place for
   pending motion, measurement, treatment or vacuum stages, or publish a shutdown
   whose transport closures were already verified. Field cutoff and motor stop
   leave the original queue latched until specimen support and vacuum are settled.
8. To abort the interrupted queue and shut down the station, sign in and open
   **Diagnostics > Shut Down Interrupted Queue…**. This is available after the
   original worker has exited or after restarting RAPID. A checklist opens. At the
   instrument, check and tick that the motors are powered on, the control rod is
   empty, every specimen is accounted for without needing the vacuum, and the tray
   and work area are clear. **Shut Down Station** works only when all are ticked. If the lift is down, for example after an
   interrupted pickup, RAPID raises it straight up to its top switch without
   moving the table. It requires fresh field cutoff, stopped axes, lift clearance, positive valve and pump OFF replies, and transport closure
   before recording the queue as aborted. With the original app session still
   open, RAPID also closes the original SQUID and susceptibility connections.
   A failed check leaves the queue pending. Use **Retry Queue Shutdown** when
   RAPID had already recorded the original terminal connection closures as the
   remaining operation.
   The same checklist opens when you quit while a stopped run still holds the
   station. If RAPID was force-quit or the PC restarted during a run, it opens at
   the next sign-in. **Quit Without Shutdown** leaves the lift, vacuum and motors
   as they are, and RAPID asks again at the next sign-in. Force-quitting doesn't
   stop the motors or the vacuum. Use the emergency stop for that.
   Review interrupted rows after settling the station. Re-run starts a new
   acquisition, while Skip and Abort exclude the row.
   If RAPID was closed, its lists start empty: check the saved results and load the
   files again.
9. To finish a single-step VB6 Up/Down pair from a saved Up acquisition, set the
   file's queue orientation to **Down** and enable **Both sides**. When starting the
   queue, select the original VB6 `.UP` for that file and step. Confirm that it
   covers the selected specimens and uses the same SQUID axis convention and gains.
   Enter the historical range factor, which must match the accepted native setting.
   For `SUSC`, transcribe each specimen's original standardized susceptibility from
   the Up pass record. RAPID measures Down without reapplying the treatment and
   links the original bytes and operator confirmation to the combined result.

### Continue a saved manual measurement

In Live Measure, choose **Save and Stop After Step** to complete the current
step and return the instrument to its safe state. When RAPID reports that the
run is saved, it has retained the original measurements and evidence. Any
previously accepted publication stays available in Data Review.
In live mode RAPID records fresh stopped-axis readbacks before confirming the save.

After relaunching, open the same specimen and sequence with the original
station settings and holder correction. Choose **Continue Saved Run** and
confirm the specimen identity, orientation, and treatment history. RAPID
verifies the saved evidence and starts with the next untouched step. Live plots
and the saved quicklook use the original measured moments for restored steps. RAPID
publishes the full sequence after the remaining steps finish and the safe
return succeeds. If a later treatment may already have started, inspect the
specimen and station before deciding whether to start a fresh run.

### Review an unexpectedly interrupted manual run

After an unexpected exit, select the original specimen in Live Measure and
open **Review Interrupted Run**. The review shows which steps have captured
readings and which had an intent recorded without a complete acquisition.
Establish the state of the instrument and the treated specimen through the
station recovery procedure. Then record the disposition under your operator
name. This preserves the original treatment evidence and any unpublished
output, clears the interrupted run, and permits an intentional new run.
The review does not issue instrument commands or accept partial measurements.

### Chain-drive queues

For a chain-drive queue, import the original profile with
`XYTable.UseXYTableAPS=False`, the chain motor's port and address, slot range,
empty-hole interval, counts per slot, and the accepted lift and turning
calibration. Select **4 Start changer** in Sample Queue. After confirming the empty rod,
enter the number physically marked on the chain slot under it. RAPID records
this observation before connecting, then checks lift clearance and relabels the
stopped chain controller. The chain has no independent absolute-slot sensor
in this workflow. The readback checks use the origin you entered.

RAPID uses the nearest calibrated empty slot for each blank or specimen and
the original specimen slot for drop-off. The chain parks at its origin for
initial loading and tray flips. The optional return commands park at the
first specimen slot in the selected order. After an interruption, use the
same recovery and shutdown commands described above.

In **Diagnostics > DC Motors**, imported stations show their participating
axes and fixed wiring. To use calibrated slots on an XY station, confirm the
empty rod and use **Home XY to Center**. On a chain station, select the marked
slot currently under the empty rod and use **Set Chain Reference**. Repeat
the reference after reconnecting. Changer movement verifies lift clearance.
Pickup and drop-off use the current verified specimen slot, with drop-off
height calculated for the imported station mode. This panel moves motors.
The native queue manages vacuum grip and specimen release.

**4 Start changer** checks specimen files and output paths in the background.
The Preflight status stays on while those checks run. **Halt** cancels the
pending start. If you edit the queue, sequence, or settings during preflight,
start the updated queue again. Native station confirmation follows a
successful preflight.

Calibration Center records proposals, approval, expiry/invalidation, and
rollback. Review/approve calibration before using its coefficients. Help →
“Where did this VB6 control go?” supplies the searchable transition map.

**Diagnostics → Calibrate Rod** opens the Bartington susceptibility procedure.
Enter the certified standard identity, height, moment susceptibility in CGS,
scan spacing, and fit threshold. The lift advances at half the entered spacing.
Enable the Bartington bridge in Settings for live mode. The procedure uses the
accepted motor and bridge configuration and asks the signed-in
operator to confirm the mounted standard and clear opening. The scan saves its
position and bridge readings, independent center check, and proposed coil position
and moment factor. Use **Halt** or **Stop Scan** to cancel. If motor settlement
requires recovery, open DC Motors and use **Recover Verify Stopped**. A No-Comm run
creates simulated evidence for practice. Registry approval stores a provenance
record. Review the proposal and apply any accepted station settings separately.

For the operator-mounted magnetic standard, select **SQUID Rod Scan** in the
same Procedure menu. Use the accepted lift and SQUID configuration with the
1× range. Enter the standard height, fine spacing, fit threshold, and maximum
baseline drift in emu. A coarse pass locates the strongest axis response, and
a fine pass measures its center inside the accepted travel. The scan repeats
the center and baseline readings and records a measurement and zero position
proposal. Review the evidence and independently verify fit and positioning
before changing station settings.

For either rod calibration, **Standard tray slot** selects automatic loading.
Choose the slot containing the standard and confirm the empty control rod and
the calibrated empty scan slot. A chain station also needs the current physical
chain reference. RAPID uses the native queue station to load the standard,
check its measured height against the certified height, and return it to its
original slot. A disagreement in height returns the standard before sensor
acquisition. Approval requires evidence of the original-slot return and
verified station shutdown. The default **Mounted by operator** uses the manual
mount workflow. No-Comm records a selected tray slot in the simulated scan.

If a tray scan is interrupted with the station still owned, use **Shutdown
Interrupted Queue** in Diagnostics. Use **Retry Queue Shutdown** when only
original connection closure remains. The original journal retains the standard
identity, slot, and last verified transfer state.

**Diagnostics → U-channel Scan** handles mounted long cores and EPR tubes.
Import the station's `MinUpDownPos`, `FloorPos`, and `UpDownMotor1cm`. Use the
accepted SQUID calibration at 1× and measure the extension from the carriage
reference to the lowest point of the full mounted assembly. Enter the
bench-verified start, end, and zero counts for a long core. For an EPR tube,
enter the tube length, sample bounds measured from its lower end, and the two
buffers. RAPID calculates the scan span and places the zero 5 cm above the
first scan position. The plan must fit both the carriage and floor envelopes.

Choose one pass at 0° or four passes at 0°, 90°, 180°, and 270°. Live turns
require a verified top lift and the accepted 0° reference. RAPID takes two
bracketing zero readings for each group of positions and checks their drift.
Each output bundle contains `scan.json` with the plan and readbacks and
`readings.csv` with VB6-style metadata and SQUID units. A completed scan also
contains `profile.csv` with baseline-corrected instrument-axis moments in emu.
The specimen orientation is retained in the manifest. No-Comm writes the same
bundle with the simulation flag. **Halt** or **Stop Scan** cancels acquisition.
The scan shows a count of saved readings. If the process exits before the scan
finishes, its `.uchannel-pending-*` folder keeps the plan and `readings.jsonl`.
Only a completed scan publishes a corrected profile to its final bundle.

**Diagnostics → Transverse Probe Scan** uses a manually mounted probe at the
configured AF lift height. Verify the turning encoder reference and select a
clear start/end interval containing the current encoder angle. Verify degausser
cooling and confirm the probe setup before starting. Set the angular
pitch, a calibrated transverse field in mT, and the 908A COM port. Close the
separate 908A Gaussmeter window before scanning. The scan checks stationary
lift and turning readbacks, then measures a signed DC peak at each angle with
a calibrated transverse ADwin ramp. The table shows each verified reading as
it arrives, with the requested angle, actual encoder angle and signed peak in
mT. **Pause** waits for the next boundary between readings and verifies AF
outputs off and both axes stopped. **Resume** rechecks the probe position
before continuing. The scan keeps the station reserved while paused.

The scan leaves the probe at the last measured angle. Use **Move to Best
Angle** to turn separately to the measured angle with the largest absolute
peak. The app verifies that the encoder and original scan evidence still
match before moving. **Stop** checks both motor axes and the AF outputs.
If either verification fails, use **Verify Safe State** in the same tool with
the original station wiring. Recovery stops and verifies the equipment in
place. A live scan flushes each verified reading to a JSONL checkpoint in the
hardware diagnostics folder before it starts the next angle. Stop and
recovery records reference the checkpoint. Use complete JSONL lines to
inspect interrupted readings. Start a new scan to obtain a best angle after
an interruption. No-Comm exercises pause, resume, and move with simulated
readings.

## Externally treated specimens

Record and load a **Thermal Routine Planning** plan in Calibration Center.
In live mode, select the named specimen and use **Start / Resume** in Live
Measure. Select the completed thermal step and enter the furnace-log
reference, recorded peak, dwell, handling temperature, and completion time.
Confirm the cooled specimen is mounted for SQUID measurement according to the
station procedure.

Measure after each furnace treatment in plan order. RAPID appends one
SQUID measurement to the specimen's verified bundle. The requested label
identifies the step, and RMG and MagIC retain the observed temperature.
The bundle provenance links each operator attestation to that step's
acquisition record. Duplicate, out-of-order, and unverifiable existing
bundles are rejected before SQUID preflight. The normal **No-Comm**
thermal plan run remains a simulation.

## Review an earlier publication

When a successful run replaces or extends a specimen's saved results, RAPID
first saves the earlier publication under `.rapidpy-history` in that specimen's
output folder. The current `provenance.json` gives the location of the prior
`archive_manifest.json` in `previous_publication.relative_path`. The neighboring
`bundle.zip` contains the earlier legacy and MagIC files, run diagnostics, and
saved acquisition evidence listed in its artifact index.

In **Data Review**, use **Open MagIC Directory** and select the folder that
contains `archive_manifest.json`. Data Review checks the ZIP members against the
recorded SHA-256 hashes and opens the earlier MagIC results without extraction.
Archives from No-Comm runs stay inside the `SIMULATED` output.

## Back up completed measurements

Set **Settings → General → Backup folder** to an existing local or network
directory outside the specimen output. After an accepted measurement and its
quicklook are saved, RAPID verifies the published files against the artifact
index and copies them to `RapidPy backups/Measurements` in that folder.
Practice runs use `RapidPy backups/SIMULATED`. The copy runs in the background.
**Live Measure** reports its status and the archive path. Use **Open MagIC
Directory** in Data Review to open a backup archive.

The primary measurement remains available if the copy fails. Pending copies
survive an app restart. Reconnect the original backup folder, select that folder
in Settings, and click **Retry Pending Backups** in Live Measure. If a newer run
has replaced the publication, RAPID uses the verified specimen history to copy
the original run.

To back up the current publication manually, use the portable console and point
the first argument to the sample's detailed record folder, which contains
`detailed_artifact_index.json`.

```powershell
.\RapidPyMainConsole.exe --backup-measurement "D:\RAPID_data\detailed_records\manual\Specimen-A" "E:\Lab backups"
```

## Start up and home the motors

Starting RAPID follows VB6: sign in, home the motors, then load the samples. RAPID asks about homing at every sign-in, and after recovery when an unfinished run had to be recovered first.

1. Sign in. In Hardware mode RAPID then asks whether to home the XY stage to center.
2. Check that the glass tube is empty, its vacuum is off, nothing is in the way and you
   can reach the emergency stop. Then answer **Yes**. RAPID raises the glass tube to the
   top limit switch, then moves the XY stage to its limit switches. **Stop** stops the
   motors where they are.
3. The **Sample Queue** page opens.

Nothing moves until you answer **Yes**; VB6 raised the glass tube before asking. With
**No**, RAPID opens without moving. **4 Start changer** homes the motors again before
every run, and **Diagnostics → DC Motors** can home them at any time.

RAPID doesn't ask in No-Communication mode, before the station INI is imported, or while
an unfinished operation needs recovery. It frees the motor ports after homing. If homing
fails, the reason stays on the screen, and RAPID emails it when notifications are on.

While homing, a 3D view shows the glass tube, the tray and the magnetometer. The tube's height and
the tray's place are to scale and follow the motor readings, a fraction of a second behind. Three
steps are ticked off beside it. Dots show where the center hole has been. Drag to turn the view,
scroll to zoom, or pick **3D**, **Front** or **Above**. The tray outline is dashed until its
switches are found, because the readings before homing are approximate. If homing stops, the view
stays at the last reading. The magnetometer and base plate are only illustrations.

VB6 also set the ARM bias to zero and discharged the IRM at this point. RAPID doesn't
touch the IRM or ARM when it starts. Homing at startup has run on simulated hardware only.

## Align the XY tray by hand

**Diagnostics → XY Tray Alignment…** is VB6's XY cup-position grid (Settings, XY tab). Use it to
centre the pickup tube over cups that aren't centred.

1. With the glass tube empty, its vacuum off and nothing in the way, open the window. RAPID asks
   you to confirm that before the first move. **Raise to top** raises the tube and sets Z to
   zero at the top switch.
2. Select a cup in the table or on the tray map, and click **Move To Cup** (or double-click the
   cup on the map). The map marks the stage's position with a crosshair and changed cups in
   amber. Open **Webcam** to watch the tube over the cup.
3. Set **View height** in mm below the top and click **Lower to view**. RAPID remembers the height.
   To change the height, set a new one and click **Lower to view** again: the tube goes deeper or
   rises from where it is. The tube won't come down between cups or over hole 46. If it touches
   something, click **Raise to top** and check the cup.
4. Nudge the tray with **−X**, **+X**, **−Y** and **+Y**. **Counts** sets the step (25 counts is
   about 0.3 mm). As in VB6, +X lowers the X count. Jogs and **Move To Cup** keep the tube where
   it is, so you can watch the cup while X and Y move. RAPID refuses, with a warning, if the tube
   is at or below the tray bottom (SampleBottom). **Move Home** and **Test All Cups** raise the
   tube first; **Lower again after Move Home and at each tested cup** brings it back down.
5. When the tube is centred, click **Set Cup**. It copies the X and Y readings into that cup's
   row. To type a value, double-click X or Y. To move the rest of the row, or every
   cup, by the same amount, tick the box before you change the cup.
6. **Test All Cups** visits the cups you list and waits at each one. **Stop After This Cup**
   and **Stop Now** stop it.
7. **Save** shows every change and asks before saving. **Revert** drops unsaved changes.

The column **Survey ΔX, ΔY** shows where the tray stopped at each cup in the latest tray survey,
compared with its saved position. Moves stay within the saved tray, plus about 1.3 mm at the
edges. Each save is kept in `calibration/xy_alignment/<YYYY-MM>/` under the data folder, with
every cup's position before and after. In No-Comm the window runs on a simulated tray and saves
under `SIMULATED`.

## Check the SQUID measurement height

**Diagnostics → SQUID Height Survey…** tests whether the set measurement position (`MeasPos`)
is where the SQUID signal is strongest. It uses a thin, magnetic rock chip. A core up to 30 mm
high works too. Its curve is smoother, because a core averages the signal over its height, and its
lower end goes half its height further down than its middle. The start message gives that depth.

Point at a dot to see its height, lift counts and signals. Switch X, Y, Z and the total on or off, show percent of the peak, or use **Zoom to Top**. The graph has the SQUID baseline subtracted. **SQUID baseline** shows the zero readings themselves, their scatter, the change by the end and the change since the previous survey, as a quick check of the SQUID. **Measurement center** starts at the fit. Type another value or drag the purple line, then press **Apply to Settings…** and confirm to save it as `MeasPos`. Nothing changes until you confirm, and practice results can't be saved. Every sample is then measured at the new height, so check the SQUID calibration with your standard first. Importing the old INI again brings its own `MeasPos` back, with a warning. **Survey History**, beside **Start Survey**, goes to the list of earlier surveys. Click one to see its graph and result again. When the top of the signal is flat, the optimal zone comes from the readings themselves and its middle is shown as the center.

Before the first run:

- Survey the tray.
- If the station has no pressure gauge, tick **Allow queue runs with no pressure reading** in
  **Settings → Vacuum**, enter your name and save.
- Confirm the AF relay wiring once on this PC. Turn the AF amplifier and any pulse supply off, open
  **RapidPy ADwin Communications Tester** and use **Relays → Relay Wiring Setup**
  ([steps](adwin-comms-user-manual.md#relay-wiring-setup)). RAPID uses it to check that the AF
  coils are off before a sample moves.

If anything is missing, **Start Survey** opens a message that lists it, and nothing moves.

1. Lay the chip flat in a cup, 45 by default, and enter its thickness. Empty the glass tube.
2. Check **Go past set position by**. The default is 10 mm. RAPID never allows more than 20 mm,
   nor anything beyond the station's `MinUpDownPos`.
3. Press **Start Survey**, read the lowest point in the message and confirm it.

RAPID homes the motors, picks the chip up and compares its height with the thickness you
entered. An empty cup or a wrong sample ends the survey there. It then reads the SQUID from
60 mm above the set position to the distance past it, in 2 mm steps, and returns the chip. The start
can be raised to 400 mm above, as long as it stays below `ZeroPos`.

The tube comes down onto the chip slowly and stops at the first touch, as in the tray survey. If the
height does not match the thickness you entered, RAPID puts the chip back and says so.

Below the first point the lift creeps at the pickup's reduced torque. It normally trails its target
by about 0.6 mm there, and each point uses the position read back. If the drive's torque shows it
pushing on something, it stops, does not try again, raises the chip and returns it. A message then
says why the survey ended early.

**Finish and Return Chip** ends the scan after the current reading. **Stop Now** stops the
lift where it is, still holding the chip. Then use **Diagnostics → Shut Down Interrupted Queue…**.

The result gives the peak's distance from the set position and the signal there as a percentage
of the peak. Within 1 % the position is good.
RAPID fits a Gaussian curve to the readings above 80 % of the peak and draws it on the plot. If the top is flat or double-humped, it draws a smooth line through the readings instead. The
shaded **optimal zone** is where that curve stays within 1 % of the peak. It is given in mm and
as the `MeasPos` values it covers, and never extends past the heights that were measured. **SQUID
Rod Scan** reports the same zone beside its proposed position. If the signal was still rising at the lowest
point, RAPID says so and suggests nothing. The result also gives the length of the flat peak. If the
scan ended before the signal fell by 1 % on both sides, the center is shown as not known and can't
be taken from the fit. Repeat the survey with a longer distance past the set position. Each survey is
kept in `calibration/squid_height/<YYYY-MM>/` under the data folder.

## Search for anything

Press **F1** or **Ctrl+K**, or type in the box at the top of the **Help** menu. The search finds
menu commands, calibrations, settings, panel buttons, old VB6 form names and sections of this
guide. Commands open as they would from their menu. Settings and buttons are shown and outlined,
never pressed.

## Send the data folder to GitHub

**File → Data Sync…** keeps the data folder in step with its GitHub repository. Tick
**Sync automatically** and set the minutes between syncs. **Sync Now** syncs at once.

- Each sync commits new and changed files, pulls from GitHub, then pushes.
- RAPID syncs only while it is open, and waits while the instrument is busy.
- Without a connection your files stay committed on this PC and go out at the next sync.
- If the same file changed here and on GitHub, RAPID sends nothing and says so. Merge the
  two versions in GitHub Desktop. RAPID never forces a push or rewrites history.
- A file over 95 MB is left out and named, because GitHub refuses it.

The data folder must be a git repository of its own, with Git installed and signed in to
GitHub. The schedule is stored in that repository on this PC. Everything in the folder is
sent, so list anything that should stay on the PC in its `.gitignore`.

At the IRM station the folder is `C:\Users\Berkeley_QDM\RAPID_data` and the private
repository is `Institute-for-Rock-Magnetism/RAPID_data`. Tray surveys go in
`calibration/tray_survey/<YYYY-MM>/tray-survey-<YYYYMMDD-HHMMSS>/` under the data folder.
No-Comm practice uses the same path under `SIMULATED`.

## Load samples and start the changer

Sample Queue follows VB6's steps and uses its names: File Registry, Changer List, Command Queue,
Start changer. **File Registry** is VB6's Sample Index Registry, and **Changer List** its Sample Settings.

1. **1 File Registry.** Choose the data folder and a sample code, or use **Find
   file…**. RAPID lists every `.sam` file in that folder and in the folders directly below
   it. The file and its folder can have different names. VB6 needed them to match. RAPID shows the locality, the sample names and the site coordinates.
   Choose the type of demagnetization step, the directions to measure and the
   measurement blocks per cycle, then select **Add to registry**. **AF** and
   **Rockmag** take their levels from the Sequence page through **Set levels…**.
   Click a file in the registry to change its settings. The registry and the changer
   list start empty each time RAPID opens, so load the files for the tray in front of you.
   Adding a file again with other settings also updates its samples in the changer list. If some have
   already run, RAPID asks whether to measure them again. Removing a file takes its samples off the list.
2. **2 Changer List.** Choose **[All]** or one file, the first cup and the load
   order, then select **Add to changer list**. RAPID skips the open hole. If a cup is
   already in use, or the file doesn't fit, it asks first. Load the tray in the order shown.
   The run options are VB6's: reload position, final position and how
   often to measure the holder. Then select **Send list to command queue**.
3. **3 Command Queue.** Check what will run, in order: **Holder**, **Meas**, **Goto**, **Flip** and
   **Fin**, with the cup, sample and file. Point at a command to see what it does. Nothing moves yet,
   and RAPID builds the list again when the changer starts. During a run each command shows whether
   it is waiting, running or done.
4. **4 Start changer.** On an XY tray, RAPID asks one question: are the samples in their
   cups, the empty cup and the glass tube empty, the tray secured and your hands clear?
   After **Yes** it homes, centers and starts measuring, as VB6 does. It doesn't go to the
   load corner or ask again. A chain changer still stops for loading. This order has been
   tested on simulated hardware, not yet on the instrument.

The changer list shows every cup, as VB6's Hole Sample List did. Click a cup for its menu:

| Menu | What it does |
|---|---|
| **Delete** | Empties the cup and leaves a gap. The Delete key does the same. |
| **Insert Sample…** | Puts one registered sample in the cup. If the sample was in another cup, it moves. |
| **Sample Info** | Shows the sample's step, status and file. |
| **Delete this and next 9 cups** | Empties ten cups, as VB6's "Delete next 9 samples" did. |
| **Delete without Gap** | Empties the cup and moves every later sample one cup back, in load order. |
| **Skip this sample** | Keeps the sample in its cup but doesn't measure it. |
| **Add files from this cup** | Sets **First sample in cup** to this cup. |

The XY stage beside the list shows the same cups and has the same menu. Dashed rings mark the cups that
**Add to changer list** would fill next. **XY stage** hides it, and it also gives way when the page is
too small. A chain changer has no stage view.

To change several cups together, drag across them, or use Ctrl-click and Shift-click, on the stage or in
the list. Then right-click the selection, or press Delete. Ctrl+A selects every cup with a sample. One
**Undo** reverts the whole change. You can also select several lines in **Details**, several files in the
registry, and several commands in the Command Queue.

**Undo** takes back the last changes, up to the start of a run. **Details** shows one line per sample.
On the Command Queue page, **Delete** takes the selected samples out of the run and marks them Skipped.
The registry and the list are locked while the changer runs.

RAPID doesn't repeat these VB6 faults:

- **Delete without Gap** left the last sample in two cups.
- Adding a file again listed its samples twice, and adding over used cups replaced samples without asking.
- A first cup on the open hole lost the first sample.
- Closing **Insert Sample** without choosing hung the program, and **Sample Info** did nothing.
- Clicking a registered file and then changing the form changed the registry before **Add to registry**.
- Sending the list twice measured every sample twice, and samples deleted after sending stayed in the queue.

This has been tested on simulated hardware, not yet on the instrument.

**Live Measure** opens when the changer starts. It has the three columns of VB6's measurement
window: the sample, the run buttons, the readings and averages on the left; the equal-area
plot with the moment below it; then the Zijderveld plot, the coordinates and the range of the
four positions. The small lift and tray at the bottom left follow the motors. **Digital Twin**
opens both in a floating panel that you can drag and resize.

Drag a panel by its title to move it, drop it on the middle of another to swap them, and drag
a gap to resize. Double-click a title to enlarge that panel or put it back. RAPID remembers the
arrangement. **More → Reset Panels** restores the default. The page shows:

- **This Run**: the command that is running and the next one. **Commands**, **Log** and **Results** switch
  between the command queue, a timed log and the finished steps. RAPID remembers the one you used.
  Each day's log is also saved as a text file in the `logs\runs` folder; **Open log folder** on the
  Command Queue page opens it.
- each zero and position as the SQUID reads it: X, Y, Z, declination and inclination, with
  the row being read marked. Zeros are as read. Positions have the baseline removed and are
  turned back to 0°.
- VB6's averages: the mean, the range of the four positions, that range divided by the
  moment, signal/drift, signal/holder, signal/induced and the CSD. Ratios are green from
  10, yellow from 1 and red below 1.
- the holder's moment, its age, and whether it is subtracted from the samples. Once the
  holder is accepted, a message at the top says why it is subtracted, or why it is too weak
  and only the average of each sample's two zeros is used. The run doesn't wait for it.
- **Change**: how far the moment and direction moved since the last step and since the first.
  **Path** adds up every step-to-step turn. A sample's first step shows dashes
- an equal-area plot, the sample's Zijderveld plot, its moment, and a table of every result
  in the run

The three plots include every step already in the sample's own file, then this run's. Point at
a step to see its values and ring it on all three. To analyze finished data, choose
**More → Open DataViewer**.

Until a step finishes, the result is marked **so far, before holder**. **Core**,
**Geographic** or **Bedding** applies to the equal-area plot, the Zijderveld plot, the result and
the table together, also while a sample is being read. The holder is always in core coordinates.
Signal/holder and the saved result appear when it finishes. The page only displays: it
doesn't change how samples are measured or what is saved.

On the real instrument **NRM**, **AF**, **TT** and **Rockmag** can be chosen. **MW**
and **Other** work in No-Communication mode. A station with pulse IRM disabled runs
only **NRM** and **TT**.

For **TT**, heat the samples in your oven and let them cool before loading them. RAPID
only measures them. Enter the temperature, then load and start as usual. RAPID lists each
file and its temperature and asks whether the samples were heated and have cooled. **No**
stops before anything moves. Measure one temperature per run.

Latitude and longitude in a `.sam` file can have any number of decimals, for example
`44.97399 -93.23277   0.5`. Keep the magnetic declination after them. VB6 reads that line by
column, so with longer numbers it takes a wrong declination and gives wrong geographic
directions. Use one decimal in files that VB6 will also open.

#### Where results are saved

On the real instrument, each result goes into the sample's own files beside its `.sam`
file, in VB6's formats:

| File | Contents |
|---|---|
| `<sample>` | One line per step: directions, moment per volume and error angle |
| `<sample>.rmg` | One line per step: moments, standard deviations, field, susceptibility and height. Each run starts with the instrument, the time and the holder moment. |
| `<step>.UP` | Every SQUID reading behind the step, for all samples in the set |
| `<step>.stat` | Signal compared with drift, holder and noise |

- Every run is added after what is already there. RAPID never rewrites or removes existing
  lines. A result is added as soon as its step finishes, so a halted run keeps its
  finished steps.
- As in VB6, field levels are in gauss. `AF 200` is 20 mT.
- The moments include RAPID's own holder and drift corrections. Recalculating from a `.UP`
  file with VB6's method gives slightly different numbers.
- VB6 kept six characters of a step's name, so `AFmax1000` became `AFmax0`. RAPID keeps the
  six characters and adds the whole name at the end of the line. Comments longer than 79
  characters and sample names longer than 22 are kept whole. A name can contain spaces if
  its sample file already exists.
- If a file is open in another program, RAPID won't start that sample. If it opens during a
  run, RAPID keeps the result and adds it at the next run.
- With a backup folder set, the sample and `.rmg` files are copied there after each step.
- Set **Settings > General > Instrument name** to the name VB6 wrote in these files, such as
  `Hargraves Magnetometer`. If it is empty, RAPID writes the operator's name.
- Practice runs never touch the files beside the `.sam` file.

In addition to these VB6-style files, RAPID keeps a detailed record of every sample in a
`detailed_records` folder beside the `.sam` file, so each project stays in one folder:

- A sample measured without a `.sam` file goes in `detailed_records/manual` in the data folder.
- Data Sync covers the data folder only. Keep the project's folder inside it to sync its records.
- While a sample is measured, it has a folder there, where every reading is saved as it is taken. Its
  files start with `detailed_`, such as `detailed_measurements.txt` (MagIC), `detailed_provenance.json`
  and `detailed_CUP-001`, a copy of the sample's results.
- As soon as the sample is finished, RAPID adds the folder to one small file for that run, such as
  `detailed_002_TT100_2027-01-05.tar.xz`, checks it and removes the folder. This runs in the background
  and doesn't hold up the instrument. Nothing is left out: the file holds the raw readings, settings
  and checks of every sample.
- After a crash or a power cut, the samples finished before it are in that file. RAPID packs the rest
  the next time it starts, with the readings of the sample that was interrupted. Only a sample that
  still needs you keeps its folder: one with an interrupted or saved manual run. During a queue, a sample
  measured Up keeps its folder until it is measured Down. A sample that waits for its backup is packed after the backup. Practice runs are not packed.
- If a file is open in another program, that sample keeps its folder and RAPID tries again by itself.
  If a packed file is missing or damaged, new records go in another file, complete.
- To look at one, use **Open File** in Data Viewer. To get the original files back, for example for the
  paginated measurement report, run `python tools/unpack_detailed_records.py <file>`.
- Keep a project's packed files together. To stay small, each holds only what is new since the one
  before. Every tenth one starts again in full.
- When a sample is measured again, RAPID takes what it needs from the sample's latest file. If the
  record was edited, or the sample's orientation changed, a new record starts.
- Older versions kept these records directly in the data folder, such as
  `fulltray-ff2e35c0ad1c`, without `detailed_` in the file names. They still open, and a sample
  set that has such a folder keeps using it. With RAPID closed,
  `python tools/move_detailed_records.py <older folder> <project folder>` copies such a folder into
  the project's own folder and checks every file. Add `--remove-old` to then delete the older one.
- `python tools/pack_detailed_records.py <project folder>` packs a project's folders without
  starting RAPID. Close RAPID first.

**Measure susceptibility** adds a
separate susceptibility step and starts off. VB6 ticked it by default.

To add a single specimen, use **Pick from a file** and enter its changer position. Paired
acquisition requires one treatment. If the queue already contains specimens
from the same index with different settings, align those rows before adding
another specimen.

## Rebuild and test

Use an environment with the declared RapidPy dependencies, setuptools, wheel,
and PyInstaller. The default build interpreter is the repository `.venv`:

```powershell
.\installer\build_rapid_main.ps1
.\.venv\Scripts\python.exe tools\test_rapid_main.py
```

The build packages a newly staged installation wheel, including metadata,
icons, common assets, helpers, and GPL licensing. Tests use isolated
configuration and Qt preferences. The manually triggered **Qualify the
portable Windows bundle** workflow runs the RAPID Main tests in separate
processes, with Sequence layout checks on a 1920 × 1080 virtual display. It also
runs the Data Review suite, then verifies the transferred package on a separate
Windows runner. The qualification artifact contains the report for that commit.
Physical station, vendor driver, and display checks use the lab's acceptance procedure.

### Measure workstation performance

Run the verifier with `-MeasurePerformance` on the oldest supported control
computer and retain its `verification.json` with the build's station evidence.
The separate Windows verification job runs the same workload on the hosted
runner.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Verify-RapidPy.ps1 `
    -RequireFullInventory -MeasurePerformance -PerformanceSpecimens 40 -PerformanceIdleSeconds 5
```

This opens an isolated offscreen No-Communication session with the simulated
vacuum pump running, then uses the Sample Queue button with synthetic specimens.
The report records process launch
to the first sampled window, idle CPU time, working set and private bytes,
queue duration, published specimen and step counts, and the 95th percentile
and longest intervals between 20 ms Qt timer ticks. CPU percentage is relative
to one logical processor. The verifier samples Windows memory every 100 ms.
The report identifies the candidate revision and records the workload at each
run so the lab can compare equivalent results on its control computers.

The portable verifier opens Sample Index and Data Review at 150% and 200%
scaling on offscreen work areas. It checks that the registry and Data Review
controls fit, that the plot, measurement table, and specimen list are reachable,
and that a maximized window keeps its state. Lab sign-off covers monitor moves
and dock or undock events on the actual workstation displays.

`StationAcceptance.md` ships beside this guide. Its evidence audit checks the
recorded bench cases and attachment hashes for the candidate revision.

## Remaining full-replacement gates

This is a **pilot candidate**. Calibrated axial and transverse AF, independent
MCC ARM bias, capacitor pulse IRM with a confirmed dedicated IRM relay,
and synchronized RRM have native execution and recovery paths. Each requires
accepted station configuration, physical interlock tests, and reference results.

- Transverse probe auto-positioning has native turning motor, calibrated ADwin
  AF and 908A DC peak integration. The station needs probe fixture clearance,
  peak fidelity and interruption acceptance with the actual meter.
- External thermal steps need a physical reconciliation against the furnace
  log and SQUID output. Automated furnace operation needs an identified
  controller, protocol, readback, and interlocks.
- Bartington and SQUID rod scans need bench acceptance for manual mounts and
  automatic tray loading. U-channel cores and EPR tubes need acceptance with the
  station's fixtures.

Vendor driver installation, fresh-Windows deployment, mixed-DPI display review,
physical fault and recovery tests, scientific reference comparisons, and lab
approval remain pending. The portable app relies on station driver installation.
Follow
`docs/rapid_hardware_acceptance_procedure_2026-08-29.md` for bench qualification.

## Verification checkpoint — 3 October 2026

The continuation suite passes all 599 tests in 82.771 seconds. The copied
portable bundle passes dependency/icon discovery and the offline six-panel,
six-helper UI smoke check on this Windows 10 computer. Packaging excludes
incompatible ICU/CRT shims discovered on the build host's tooling PATH, so Qt
uses the Windows ICU API. Reproduce the checks with:

```powershell
.\installer\verify_rapid_main.ps1 -Bundle .\dist\RapidPy
```

This validates offline launch on this computer; it does not replace a fresh
Windows deployment or instrument/scientific acceptance.


## Station relay wiring

In `rapid-main`, open **Settings → AF Demag** to view relay roles, active-low bits, physical output words and who confirmed them. An active-low bit reads high when disconnected. Version 1 wiring stays all active-high until updated. **Edit wiring...** saves a proposal and blocks AF firing until an operator confirms the wiring on the ADwin-light-16. Open **Relay Wiring Setup...** in the ADwin tester on the station. RAPID main loads the confirmed wiring when idle. This applies to live AF treatment and automated field calibration. Pulse IRM requires a confirmed IRM output. Backfield operation requires a separate verified polarity route. [ADwin tester instructions](adwin-comms-user-manual.md#relay-wiring-setup)
