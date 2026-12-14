# RapidPy XYZ Control

**Bench-untested.** The application has been exercised with fake motors and offscreen Qt. Physical motion, switch polarity, station calibration, stopping time and the packaged launcher still need bench verification.

In the Windows suite, **RapidPy XYZ Control** replaces the separate Changer XY Control and Up/Down Control launchers. Both original panels remain available from source for development. Use one motor application at a time. An unfinished operation still belongs to the panel that started it. Use that original version or source panel for recovery before starting new motion in XYZ.

## Start and connect

Launch **RapidPy XYZ Control** from the Start menu after a suite installation. From a source checkout with RapidPy dependencies installed, use `python RapidPy/xyz_control/main.py` from the repository root. The wheel entry point is `rapid-xyz`.

XYZ keeps its own [station settings](../RapidPy/xyz_control/xyz_control/settings.py) in `~/.rapidpy_xyz_control.json`. **RAPID’s No-Comm switch applies only to RAPID main. XYZ can connect to real hardware while that switch is on.** Opening XYZ leaves motion disarmed and ports closed.

### First launch

When the XYZ file is absent, the console summarizes a one-time import. Check the saved values against the instrument before connecting, especially if the old panel had Up/Down disabled. XYZ imports its saved lift port even in that case.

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
3. Turn on **Motion armed** only when ready. Use **Home Z** to reference the lift at its top switch. Use **Home XY** and confirm the rod is empty and clear. The table searches the negative and center switches, then verifies the reference against XYZ’s saved home counts.
4. For rotation, check the physical reference before selecting **Set turn zero** and confirming. This relabels the stationary encoder at its current orientation. It does not seek a physical index.
5. Select a motion using the controls below. Disarm when finished. Arming and references are never restored from a saved layout.

## If homing does nothing

Keep motion disarmed while investigating. If you cannot confirm standstill, use **STOP ALL** and follow the station’s emergency procedure. Check motor power, the emergency stop (e-stop) state and the drive LEDs. Record any fault light or blink pattern. A working serial connection can still return positions when the motor has no drive power.

While connected and idle, select **Motor status** in the header. It works without arming, including after a failed home. It only reads the drives and leaves faults and references unchanged. Use **Copy** in **Console** to save the trace and the status lines before disconnecting.

Each axis line identifies the port and address. The hexadecimal polling and internal words come from commands 0 and 20. The switch labels use the [VB6 homing checks](../VB6/frmDCMotors.frm). Z top is hit when bit 4 is set. X negative and home are hit when bits 4 and 5 respectively are clear. Y uses bits 5 and 6 the same way. Compare the reported switches with the physical position. The other fields show actual and target counts, both velocity readings, position error and estimated torque in controller units. `n/a` means torque was unavailable. Save the raw words for drive-specific fault interpretation.

During **Home** or **Home all**, `TX` shows what XYZ sent and `RX` shows the reply for the indicated axis. A reply starting with `!` is a refusal (NAK). A missing reply leaves command acceptance unknown. **Did not move** means the encoder changed by fewer than 20 counts during a search and the requested switch was still missing. XYZ reports the start and end counts, the move reply and both status words before ending the search. An unavailable word includes the read error. Check the cause and follow the fault or recovery banner before attempting another home.

## Read and control the twin

The top strip keeps **STOP ALL**, the arming switch, connection, top switch and aligned slot visible. The header displays motion and reference status. Amber banners explain refusals and pending recovery. The motion card lists actual and target encoder counts and the reference state of each axis. Drag card headers or dividers to rearrange the workspace. **Reset layout** restores its default arrangement. Layout and window geometry are saved on close.

The engraved cup map uses a crosshair and maroon ring for the current position and a gold ring for the selected cup. The cutaway uses a solid marker for readback and a dashed marker for the preview. **Auto-track** expands and scrolls the card to follow the changing axis. Switching it off leaves readback active. The tray and cutaway stack in a narrow card.

| Action | How to use it |
| --- | --- |
| Move to a slot | Click a numbered cup or the dark empty hole. Review both counts, then choose **Move**. Double-clicking a slot commits immediately when armed. X moves first and Y follows after verification. |
| Select LOAD | Home both axes first. LOAD uses the corner measured at the negative switches during homing. Click to preview, then choose **Move** or double-click. XYZ refuses a corner outside the calibrated envelope. The center hole selects cup 46. Use **Home XY** to reference the stage. |
| Set free XY | Drag the solid changer marker and release. Review the counts and choose **Confirm XY move**. A free target can lie between holes and prevent lowering the lift. |
| Set lift depth | Drag along the vertical rod. The preview snaps near top, load, SQUID and configured coil landmarks. Release, check the numeric Z target and press **Move** or **Enter** with the cutaway focused. The wheel and arrow keys adjust the preview by one count. |
| Cancel a preview | Press **Esc**, right-click either view or choose **Cancel**. Use **STOP ALL** for a command already in progress. |
| Jog or go to a count | Choose X, Y, Z or Turn. Enter a step and choose **Jog −** or **Jog +**, or enter an absolute count and choose **Go to**. These buttons commit directly. |

Z is zero at the top and negative below it. **Console** identifies the source of each cutaway landmark. The display uses available RAPID geometry, imported INI values and saved Up/Down positions. Positions outside the saved Z limits are excluded from snapping. Without a lift scale, use the numeric controls. XYZ retains sample height without applying specimen-centering offsets. Numbered cups always use their saved controller counts.

## Interlocks and faults

The [controller](../RapidPy/xyz_control/xyz_control/controller.py) applies the same checks to the motion card and twin commands.

- A move needs arming, a verified reference for the requested axis, and fresh stationary readbacks. Homing establishes a reference and still requires arming. The idle scan runs every 500 ms. Data aged two seconds blocks dispatch. During a command the twin uses that command’s position samples.
- XY travel and homing require a referenced lift near zero and an active top switch. XYZ never raises the lift implicitly. Every below-top Z target requires homed XY and exactly one aligned calibrated slot or hole using [RAPID’s slot tolerance](../RapidPy/rapid_main/rapid_main/queue_station.py).
- Absolute moves and jogs use [XYZ’s limits](../RapidPy/xyz_control/xyz_control/station.py). XY spans calibrated slot and home coordinates on each axis. Turn is bounded to one full revolution on either side of zero. Z uses the saved minimum and maximum raw counts. Homing uses separate switch-limited reference searches.
- Commands run individually under the shared hardware operation lease and safety journal. Another owner or unresolved operation blocks admission. Follow the banner to recover in the owning application. XYZ does not operate vacuum, SQUID acquisition, coils or field outputs.
- A failed motion or readback invalidates references. Check the cause before disconnecting, reconnecting and referencing again. A fault or stale display can retain the last observed counts.

## Stop and close

**STOP ALL** cancels further dispatch, disarms and requests a halt on every connected motor, even during homing. A serial transaction already in progress can delay the halt on that port. A halt request alone does not prove standstill. Verify the instrument before resuming. Re-arm and re-home after stopping.

Closing requests the same stop, waits for the worker, verifies zero velocity and stable position twice on each connected axis, and releases the ports and lease. If verification fails, the window stays open. Check the instrument and use **Recover now** on the original connections. After a restart, choose **Connect for recovery** to verify a stop on the original bindings. Recovery never resumes the interrupted move. If standstill cannot be confirmed, follow the station’s emergency procedure and keep motion disarmed.

