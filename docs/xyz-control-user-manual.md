# RapidPy XYZ Control

**Bench-untested.** The application has been exercised with fake motors and offscreen Qt. Physical motion, switch polarity, station calibration, stopping time and the packaged launcher still need bench verification.

In the Windows suite, **RapidPy XYZ Control** replaces the separate Changer XY Control and Up/Down Control launchers. Both original panels remain available from source for development. Use one motor application at a time. An unfinished operation still belongs to the panel that started it. Use that original version or source panel for recovery before starting new motion in XYZ.

## Start and connect

Launch **RapidPy XYZ Control** from the Start menu after a suite installation. From a source checkout with RapidPy dependencies installed, use `python RapidPy/xyz_control/main.py` from the repository root. The wheel entry point is `rapid-xyz`.

XYZ keeps its own [station settings](../RapidPy/xyz_control/xyz_control/settings.py) in `~/.rapidpy_xyz_control.json`. **RAPID’s No-Comm switch applies only to RAPID main. XYZ can connect to real hardware while that switch is on.** Opening XYZ leaves motion disarmed and ports closed.

### First launch

When the XYZ file is absent, choose **Console** in the header to review the one-time import. Check the saved values against the instrument before connecting, especially if the old panel had Up/Down disabled. XYZ imports its saved lift port even in that case.

| Source | Values copied into XYZ |
| --- | --- |
| `~/.rapidpy_changer_xy_control.json` | X, Y and Up/Down ports, saved cup pairs and settings file path |
| Changer XY’s INI | Motor addresses, speeds, travel parameters, lift scale and landmarks, XY home and any missing cup pairs. XYZ ignores INI port numbers. |
| `~/.rapidpy_updown_settings.json` | Z minimum and maximum counts, pickup, dropoff, measurement target, susceptibility position, velocity, jog step and sample height |

Top is encoder zero. Turn starts disabled unless a previous app saved a turn port. XYZ leaves the old files untouched. Once the XYZ file exists, changes to those files or the INI do not replace the saved calibration. Check **Console** for missing values. XY requires all 100 cup pairs and home. Verify the local settings before use if any source is missing.

### Ports

Open **Ports** in the header while disconnected. Choose a listed QuickSilver controller port and address (1–254) for each axis, or choose **Disabled**. **Refresh** lists port names and descriptions without probing. A saved port missing from the list stays marked *not listed*. **Revert** restores saved choices. **Save** applies them to XYZ only. The transport is 57600 baud, no parity, 8 data bits and 2 stop bits.

If RAPID has a complete motor map, **Use RAPID’s motor map** fills the four port and address fields for review before saving. The [COM Port Mapper tray editor](../RapidPy/com_port_mapper/com_port_mapper/tray_ports.py) saves to the same optional RAPID profile (`RAPID_CONFIG` or `~/.rapid/config.json`). Amber warnings identify other assignments such as SQUID. Check wiring before proceeding. Two axes cannot use the same port **and** address.

You can disable any axis. Its row reads **Not configured**. With turn disabled, X, Y and Z still work. A single enabled table axis can be referenced and jogged with verified lift clearance. Cup moves and lowering Z require both X and Y. Disabling Z blocks all XY travel and homing.

### Connect and reference

1. Check that the instrument is available and the path is clear. Review the port map and count limits in **Console**. Opening the window leaves the motors disconnected and motion disarmed.
2. Select **Connect**. This opens only the enabled motor connections and verifies stopped readbacks. Check the top switch and encoder readings.
3. If a reference switch is missing, XYZ offers **Home all**. Accept only after checking that the rod is empty and the path is clear. This arms motion and references Z, then the enabled table axes. Choose **Not now** to stay disarmed. To reference manually, turn on **Motion armed** when ready. On **Z lift**, use **Home Z** to reference the lift at its top switch. On **XY stage**, use **Home XY** and confirm the rod is empty and clear. The table searches the negative and center switches, then verifies the reference against XYZ’s saved home counts.
4. For rotation, check the physical reference before selecting **Set turn zero** and confirming. This relabels the stationary encoder at its current orientation. It does not seek a physical index.
5. Select a motion using the controls below. Disarm when finished. Arming and references are never restored from a saved layout.

## If homing does nothing

Keep motion disarmed while investigating. If you cannot confirm standstill, use **STOP ALL** and follow the station’s emergency procedure. Check motor power, the emergency stop (e-stop) state and the drive LEDs. Record any fault light or blink pattern. A working serial connection can still return positions when the motor has no drive power.

While connected and idle, select **Motor status** in the header. It works without arming, including after a failed home. It only reads the drives and leaves faults and references unchanged. Use **Copy** in **Console** to save the trace and the status lines before disconnecting.

Each axis line identifies the port and address. The hexadecimal polling and internal words come from commands 0 and 20. The switch labels use the [VB6 homing checks](../VB6/frmDCMotors.frm). Z top is hit when bit 4 is set. X negative and home are hit when bits 4 and 5 respectively are clear. Y uses bits 5 and 6 the same way. Compare the reported switches with the physical position. The other fields show actual and target counts, both velocity readings, position error and estimated torque in controller units. `n/a` means torque was unavailable. Save the raw words for drive-specific fault interpretation.

During **Home** or **Home all**, `TX` shows what XYZ sent and `RX` shows the reply for the indicated axis. A reply starting with `!` is a refusal (NAK). A missing reply leaves command acceptance unknown. **Did not move** means the encoder changed by fewer than 20 counts during a search and the requested switch was still missing. XYZ reports the start and end counts, the move reply and both status words before ending the search. An unavailable word includes the read error. Check the cause and follow the fault or recovery banner before attempting another home.

## Arrange the workspace

The tabs share a row with the top switch, slot, **Connect**, **Motion armed**, **Home all** and **STOP ALL**. The header also includes **Motor status**, **Speed limits**, **Ports**, **Console** and **Reset layout**. Amber banners explain refusals and pending recovery. Changing tabs clears a pending preview or confirmation. A command already running continues.

| Tab | Cards and actions |
| --- | --- |
| **Overview** | Check actual counts, the preview or active target, reference state and configured manual speed for all four axes. In **All motors**, choose a field to compare the four drives over the same time span. |
| **XY stage** | Use the controls beside the engraved tray in **Tray**. Check X and Y in their separate telemetry cards. Choose X or Y for a jog or absolute count. |
| **Z lift** | Use the controls beside the cutaway in **Z lift** and check Z telemetry. Select a saved landmark and choose **Preview landmark** to review its counts before **Move**. |
| **Rotator** | Verify the physical reference, then use **Turn angle** to preview a rotation. Review the target in **Turn controls** and watch **Turn telemetry**. |

The log is hidden by default. Choose **Console** to show or hide it on all tabs. Every tab shares the same log, including lift torque at connection and the homing trace. **Clear** clears it everywhere. **Copy** copies the selection or the entire log. If the controls say **Not configured — set in Ports**, disconnect and check the bindings in **Ports**.

Drag a card header to a highlighted destination or right-click it to choose a move or swap. Use the chevron to collapse or expand a card. Drag a thin divider to resize, or double-click to reset that split. **Reset layout** resets only the current tab. Closing saves the selected tab, console visibility, all tab layouts and the window geometry. Layouts saved before the combined Tray and Z lift cards open with the new defaults.

## Set manual speeds and limits

In **XY stage**, **Z lift** or **Rotator**, edit either **Speed** field. The other field previews the conversion as you type. Press **Enter** or leave the field to save. Check the allowed range under the fields and the saved command in **Overview**. X and Y share one speed. Turn also shows revolutions per second. These are estimates of commanded speed. Acceleration, load and travel distance affect the speed attained.

Calibrated speeds and limits display one decimal place. Raw speeds remain integers. Saving an unchanged field preserves its exact value, including the default Z minimum of 0.05 cm/s shown as 0.1. A hard maximum near 6.57 cm/s displays as 6.6. Selecting that maximum still respects the exact cap.

Open **Speed limits** in the header to edit the minimum and maximum for each group. Enter a positive minimum below the maximum and stay within the displayed hard maximum. The range must contain a whole raw command of at least 1. XYZ rounds the lower endpoint up and the upper endpoint down to whole raw units. Invalid limits leave the previous settings in effect. If a saved speed falls outside the limits, the controller blocks moves for that group until you choose an allowed speed or correct the limits.

| Group | Initial range before the hard cap | Hard cap in the saved station calibration |
| --- | --- | --- |
| XY | 0.1–10 cm/s | `ChangerSpeed` |
| Z | 0.05–10 cm/s | `LiftSpeedFast` |
| Turn | 1–360 deg/s | `TurningMotor1rps` (one revolution per second) |

The settings apply to **Jog**, **Go to**, cup and LOAD moves, free targets, lift landmarks and angle moves. At **10 cm/s or faster**, confirm each XY or Z move. **No** is the default. **STOP ALL** cancels the request. An XY positioning retry uses half the configured speed. If that would fall below the minimum, XYZ refuses the retry. Homing retains the VB6 table and lift speeds, independent of these settings.

XYZ saves the raw commands (`xy_velocity_raw`, `z_velocity_raw`, `turn_velocity_raw`) and physical `speed_limits` in `~/.rapidpy_xyz_control.json`. Older snapshots retain their Z velocity and start XY and Turn at the saved `ChangerSpeed` and `TurnerSpeed`. With no previous Z velocity, a calibrated lift starts at 1 cm/s capped by `LiftSpeedFast`. Changing speed does not move a motor or overwrite the INI.

### How XYZ converts speed

The [speed model](../RapidPy/xyz_control/xyz_control/speed.py) divides raw velocity by `|TurningMotor1rps| / |TurningMotorFullRotation|` to get encoder counts per second. The Berkeley INI uses 16,000,000 / 8,000 = 2,000. XYZ uses the local station calibration even when RAPID supplies the cutaway scale.

- **Z** divides encoder counts/s by `|UpDownMotor1cm|`. At 961 counts/cm, 1 cm/s is 1,922,000 raw. Without this calibration, manual Z moves are blocked.
- **XY** averages the available X and Y counts/cm estimates from adjacent calibrated cups, ignoring deltas under 100 counts. X column spacing is 1.32 × 0.88 × 2.54 cm and Y spacing is 1.32 × 2.54 cm. With the repository’s Berkeley INI, 1 cm/s is about 1,521,923 raw and 10,000,000 raw caps XY at about 6.57 cm/s. Saved tray positions can change this estimate. Without a usable pitch the row labels the legacy reference estimate, which maps `ChangerSpeed` to 10 cm/s.
- **Turn** divides encoder counts/s by the absolute counts per revolution and multiplies by 360 for deg/s. At 8,000 counts/revolution, 3,000,000 raw gives 0.1875 rev/s or 67.5 deg/s.

## Read live telemetry

Sampling begins after a successful connection, even with motion disarmed. The graph cards show up to ten minutes of in-memory history. Each axis card stacks four plots on a common time scale. Zero seconds is the live edge, or the instant you paused. Negative times are earlier. The readout beside each plot is the last value in the displayed interval. The indicated Hz is the recent measured sample rate. It varies with port traffic and may fall during motion.

| Field | Meaning |
| --- | --- |
| **Torque** | Signed drive estimate from register 9 in raw units. **Torque not reported by this drive** means that channel is unavailable. A blank CSV field is not a zero reading. |
| **Velocity** | The two signed velocity words from register 7, in raw drive units. The first trace uses the row color and the second is purple. |
| **Position error** | Signed tracking error reported by the controller in register 6, in raw counts. |
| **Position** | Actual encoder count from register 1. The CSV also includes the drive target from register 0, which can differ from a pending preview. |

Choose **30 s**, **2 min** or **10 min**. **Pause** freezes that card while sampling and motor control continue. Drag the history slider left to look back, then select **Live** to return. **Autoscale** fits each vertical axis independently. Turn it off to keep the scale fixed and use the plot wheel to adjust it.

Dashed lines mark move start (teal), move end (maroon), homing (blue) and gaps (amber). Hover over the footer for event times and gap reasons. Markers describe command activity and do not prove standstill. A failed telemetry read leaves a gap and the sampler waits before retrying. The independent stopped-position scan, clearance checks and motion observer still govern operation. Use **STOP ALL** to stop motion.

Choose **Export CSV** and select a file. The export captures the interval visible when you clicked, including all channels for that axis or all four axes from **All motors**, regardless of the selected metric. Rows include a monotonic timestamp in seconds, axis, port, drive name, target, actual position, error, both velocities, torque, gap reason and event. Subtract timestamps to measure elapsed time. Export before closing or changing port assignments.

## Read and control the twin

The engraved cup map uses a crosshair and maroon ring for the current position and a gold ring for the selected cup. The cutaway uses a solid marker for readback and a dashed marker for the preview. Each view has its own **Auto-track** setting. It expands and scrolls the card to follow the changing axis. Switching it off leaves readback active.

| Action | How to use it |
| --- | --- |
| Move to a slot | Click a numbered cup or the dark empty hole. Review both counts, then choose **Move**. Double-clicking a slot requests the move when armed. X and Y travel together at the shared XY speed. |
| Select LOAD | Home both axes first. LOAD uses the corner measured at the negative switches during homing. Click to preview, then choose **Move** or double-click. XYZ refuses a corner outside the calibrated envelope. The center hole selects cup 46. Use **Home XY** to reference the stage. |
| Set free XY | Drag the solid changer marker and release. Review the counts and choose **Confirm XY move**. A free target can lie between holes and prevent lowering the lift. |
| Set lift depth | Drag along the vertical rod. The preview snaps near top, load, SQUID and configured coil landmarks. Release, check the numeric Z target and press **Move** or **Enter** with the cutaway focused. The wheel and arrow keys adjust the preview by one count. |
| Cancel a preview | Press **Esc**, right-click either view or choose **Cancel**. Use **STOP ALL** for a command already in progress. |
| Jog or go to a count | Choose X, Y, Z or Turn. Enter a step and choose **Jog −** or **Jog +**, or enter an absolute count and choose **Go to**. These buttons commit directly. |

Z is zero at the top and negative below it. **Console** identifies the source of each cutaway landmark. The display uses available RAPID geometry, imported INI values and saved Up/Down positions. Positions outside the saved Z limits are excluded from snapping. XYZ retains sample height without applying specimen-centering offsets. Numbered cups always use their saved controller counts.

## Rotator

If **Turn angle** reads **Not configured — set in Ports**, assign the turn axis while disconnected. After connecting, **Not zeroed** means only the raw counts are known. Verify the stationary axis is at physical zero, arm motion and confirm **Set turn zero**. The triangle at the top of the dial marks that reference. A disconnected dial greys out its last reading. Check the reference again after reconnecting.

XYZ uses the [VB6 angle convention](../VB6/frmDCMotors.frm#L964). **Actual angle** is `(position / -TurningMotorFullRotation) × 360` degrees. The readout keeps complete turns and shows the same position as whole turns plus remaining degrees, fractional turns (angle divided by 360) and raw counts. Only the maroon needle wraps at 360°. Zero is at the top and angles increase clockwise. During motion, **Clockwise** or **Counterclockwise** follows changes in the encoder reading.

With `TurningMotorFullRotation = -8000`, the display shows 90.0° at +2000 counts and −90.0° at −2000 counts. At −90.0° the needle points to 270°. A reading of 10000 counts gives 450.0° (1 turn + 90.0°, or +1.25 turns) with the needle at 90°.

1. Click the dial or drag its gold needle to preview an angle from 0° up to but excluding 360° in 1° steps. The target field and count update while you drag. Hold **Shift** for 0.1° steps. For signed angles or a full turn, enter **Target angle** within the turn limits and choose **Preview**. With limits of −8000 to +8000 counts and the calibration above, the range is −360° to +360°.
2. Check the gold ring, arrow and **Travel** value. CW means clockwise and CCW means counterclockwise on the dial. Each full circle represents another revolution. Check the signed **TURN** count beside **Move**. The route can exceed one revolution even when the headings are close.
3. With **Motion armed** on, press **Move** in **Turn controls** to start. **Esc**, **Cancel** or a tab change clears the preview. Use **STOP ALL** for a move already underway. The count-based **Go to** and jog buttons still act directly.

Like [VB6 TurningMotorRotate](../VB6/frmDCMotors.frm#L2096), XYZ uses an [absolute target](../VB6/frmDCMotors.frm#L920) of `floor(-TurningMotorFullRotation × angle / 360)`. This rounds toward negative infinity. Floating-point arithmetic can put a result just below a whole count, so check the previewed **TURN** count. **Travel** uses that count.

Preview leaves the encoder reference unchanged. The current position determines travel only. For example, from −2000 counts, clicking 270° previews +6000 counts and a full clockwise turn. Entering −90° previews −2000 counts and zero travel. A target of 0° always means zero counts. XYZ refuses targets outside the soft limits, including 450° with the limits above.

## Interlocks and faults

The [controller](../RapidPy/xyz_control/xyz_control/controller.py) applies the same checks to the motion card and twin commands.

- A move needs arming, a verified reference for the requested axis, and fresh stationary readbacks. Homing establishes a reference and still requires arming. The idle scan runs every 500 ms. Data aged two seconds blocks dispatch. During a command the twin uses that command’s position samples.
- XY travel and homing require a referenced lift near zero and an active top switch. XYZ never raises the lift implicitly. Every below-top Z target requires homed XY and exactly one aligned calibrated slot or hole using [RAPID’s slot tolerance](../RapidPy/rapid_main/rapid_main/queue_station.py).
- Absolute moves and jogs use [XYZ’s limits](../RapidPy/xyz_control/xyz_control/station.py). XY spans calibrated slot and home coordinates on each axis. Turn is bounded to one full revolution on either side of zero. Z uses the saved minimum and maximum raw counts. Homing uses separate switch-limited reference searches.
- Commands run individually under the shared hardware operation lease and safety journal. Another owner or unresolved operation blocks admission. Follow the banner to recover in the owning application. One test is allowed alongside: USB-234 Output Test can hold or switch the rod vacuum valve (DIO6) and cooling air (DIO2) while XYZ connects, homes or moves. Its other outputs wait until XYZ stops. Turning the rod vacuum off during a move can drop a sample. XYZ does not operate vacuum, SQUID acquisition, coils or field outputs.
- A failed motion or readback invalidates references. Check the cause before disconnecting, reconnecting and referencing again. A fault or stale display can retain the last observed counts.

## Stop and close

**STOP ALL** cancels further dispatch, disarms and requests a halt on every connected motor, even during homing. A serial transaction already in progress can delay the halt on that port. A halt request alone does not prove standstill. Verify the instrument before resuming. Re-arm and re-home after stopping.

Closing requests the same stop, waits for the worker, verifies zero velocity and stable position twice on each connected axis, and releases the ports and lease. If verification fails, the window stays open. Check the instrument and use **Recover now** on the original connections. After a restart, choose **Connect for recovery** to verify a stop on the original bindings. Recovery never resumes the interrupted move. If standstill cannot be confirmed, follow the station’s emergency procedure and keep motion disarmed.

