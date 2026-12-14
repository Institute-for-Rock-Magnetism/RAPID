# RapidPy XYZ Control

**Bench-untested.** The application has been exercised with fake motors and offscreen Qt. Physical motion, switch polarity, station calibration, stopping time and the packaged launcher still need bench verification.

In the Windows suite, **RapidPy XYZ Control** replaces the separate Changer XY Control and Up/Down Control launchers. Both original panels remain available from source for development. Use one motor application at a time. An unfinished operation still belongs to the panel that started it. Use that original version or source panel for recovery before starting new motion in XYZ.

## Start and connect

Launch **RapidPy XYZ Control** from the Start menu after a suite installation. From a source checkout with RapidPy dependencies installed, use `python RapidPy/xyz_control/main.py` from the repository root. The wheel entry point is `rapid-xyz`.

XYZ reads the same [station profile](../RapidPy/rapid_main/rapid_main/config.py) as RAPID main at startup. `RAPID_CONFIG` selects the file, defaulting to `~/.rapid/config.json`. Check **COM Port Mapper** and **RAPID Settings** if the amber banner says **Not configured**. Reopen XYZ after correcting the profile. There are no local port overrides.

The station requires an accepted XY calibration, four unambiguous motor bindings, controller speeds, lift scale and travel, XY home and calibrated slot pairs including the empty hole. The Berkeley QuickSilver map is X on COM3, Y on COM4, lift on COM5 and turn on COM6, each at address 16 and 57600 baud, no parity, 8 data bits, 2 stop bits. XYZ uses the profile values. No-Comm blocks hardware connection.

1. Check that the instrument is available and the path is clear. Review the port map and count limits in **Console**. Opening the window leaves the motors disconnected and motion disarmed.
2. Select **Connect**. This opens the configured motor connections and verifies stopped readbacks. Check the top switch and encoder readings.
3. Turn on **Motion armed** only when ready. Use **Home Z** to reference the lift at its top switch. Use **Home XY** and confirm the rod is empty and clear. The table searches the negative and center switches, then verifies the reference against the profile.
4. For rotation, check the physical reference before selecting **Set turn zero** and confirming. This relabels the stationary encoder at its current orientation. It does not seek a physical index.
5. Select a motion using the controls below. Disarm when finished. Arming and references are never restored from a saved layout.

## Read and control the twin

The top strip keeps **STOP ALL**, the arming switch, connection, top switch and aligned slot visible. The header displays motion and reference status. Amber banners explain refusals and pending recovery. The motion card lists actual and target encoder counts and the reference state of each axis. Drag card headers or dividers to rearrange the workspace. **Reset layout** restores its default arrangement. Layout and window geometry are saved on close.

The solid marker follows motor readback. A dashed marker previews a target. **Auto-track** expands and scrolls the twin card to follow the changing axis when needed. Switching it off leaves readback active. The tray and cutaway stack in a narrow card.

| Action | How to use it |
| --- | --- |
| Move to a slot | Click a numbered cup or the dark empty hole. Review both counts, then choose **Move**. Double-clicking a slot commits immediately when armed. X moves first and Y follows after verification. |
| Set free XY | Drag the solid changer marker and release. Review the counts and choose **Confirm XY move**. A free target can lie between holes and prevent lowering the lift. |
| Set lift depth | Drag along the vertical rod. The preview snaps near top, load, SQUID and configured coil landmarks. Release, check the numeric Z target and press **Move** or **Enter** with the cutaway focused. The wheel and arrow keys adjust the preview by one count. |
| Cancel a preview | Press **Esc**, right-click either view or choose **Cancel**. Use **STOP ALL** for a command already in progress. |
| Jog or go to a count | Choose X, Y, Z or Turn. Enter a step and choose **Jog −** or **Jog +**, or enter an absolute count and choose **Go to**. These buttons commit directly. |

Z is zero at the top and negative below it. Station markers represent raw lift landmarks. XYZ does not infer specimen height or apply specimen-centering offsets. The cutaway can therefore report an unknown specimen position. An unavailable XY scale means metric pitch is missing. Numbered targets still use the measured controller counts.

## Interlocks and faults

The [controller](../RapidPy/xyz_control/xyz_control/controller.py) applies the same checks to the motion card and twin commands.

- A move needs arming, a verified reference for the requested axis, and fresh stationary readbacks. Homing establishes a reference and still requires arming. The idle scan runs every 500 ms. Data aged two seconds blocks dispatch. During a command the twin uses that command’s position samples.
- XY travel and homing require a referenced lift near zero and an active top switch. XYZ never raises the lift implicitly. Every below-top Z target requires homed XY and exactly one aligned calibrated slot or hole using [RAPID’s slot tolerance](../RapidPy/rapid_main/rapid_main/queue_station.py).
- Absolute moves and jogs use the [profile-derived limits](../RapidPy/xyz_control/xyz_control/station.py). XY spans calibrated slot and home coordinates on each axis. Turn is bounded to one full revolution on either side of zero. Z ends at the shallower of the carriage limit and one count above the floor obstruction. Homing uses separate switch-limited reference searches.
- Commands run individually under the shared hardware operation lease and safety journal. Another owner or unresolved operation blocks admission. Follow the banner to recover in the owning application. XYZ does not operate vacuum, SQUID acquisition, coils or field outputs.
- A failed motion or readback invalidates references. Check the cause before disconnecting, reconnecting and referencing again. A fault or stale display can retain the last observed counts.

## Stop and close

**STOP ALL** cancels further dispatch, disarms and requests a halt on every connected motor, even during homing. A serial transaction already in progress can delay the halt on that port. A halt request alone does not prove standstill. Verify the instrument before resuming. Re-arm and re-home after stopping.

Closing requests the same stop, waits for the worker, verifies zero velocity and stable position twice on each axis, and releases the ports and lease. If verification fails, the window stays open. Check the instrument and use **Recover now** for an unfinished XYZ operation on its original connections. Recovery verifies a stop in place and never resumes the interrupted move. A pending record survives restart. If standstill cannot be confirmed, follow the station’s emergency procedure and keep motion disarmed.

