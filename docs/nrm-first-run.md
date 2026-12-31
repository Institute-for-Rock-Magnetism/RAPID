# First NRM run from RAPID Main

RAPID Main's queue has passed tests on simulated hardware only. The motors, SQUID and
vacuum valves were tested on the station with XYZ Control, VRM Logger and USB-234
Output Test. Use one expendable sample and stay at the emergency stop.

## Before opening RAPID Main

1. Close XYZ Control, USB-234 Output Test, VRM Logger and VB6. Their ports can't be shared.
2. Keep the IRM and ARM lines off the USB-234, and the pulse IRM supply off. DIO1 low fires the IRM.
3. Check what DIO5 is wired to. RAPID switches it as the vacuum pump; only the rod valve (DIO6)
   has been confirmed.
4. Turn the ADwin on. With AF enabled in the INI, the queue won't start unless it answers.
5. Empty the rod and clear the space under it.

## Settings, once

1. **Settings → Import VB6 INI…** and choose `VB6\settings\Paleomag_v3.INI`.
2. Answer **Yes** to **Use This PC's Ports**: X COM4, Y COM5, lift COM6, turning COM7, SQUID COM3.
3. **General**: enter the operator and a new, writable data folder.
4. **Vacuum → Runs Without a Pressure Gauge**: tick it and enter the approver's name.
5. Turn off **Start in No-Comm mode**, save, and restart RAPID Main.

From now on RAPID asks to home the motors each time you sign in. Answer **Yes** only with the
glass tube empty, the vacuum off and your hand at the emergency stop. The glass tube goes to the
top first, then X and Y move. It has run on simulated hardware only. **No** moves nothing.

## First: the tray survey

**Diagnostics → Tray Survey…** touches the floor of every cup except 46 with the empty glass
tube. It practises homing, cup moves and the lift with nothing to drop, and shows how flat the
tray is. It uses the motors only, so the ADwin, SQUID and vacuum can stay off. It has run on
simulated hardware only.

1. Empty the tray and the glass tube. Keep the vacuum off.
2. Stay at the emergency stop. Leave **Cups** at the five it suggests: four corners and the middle.
3. Press **Start Survey** and confirm. RAPID homes the lift, X and Y. If the lift drive doesn't
   report torque, it stops before anything moves.
4. Over each cup the tube comes down at 5 cm/s, then at 1 cm/s for the last centimetre. It uses the
   pickup's 28% torque, touches twice, and goes back to the top. It rises at VB6's lift speed,
   about three times the speed set in XYZ Control.
5. Check the five results. **Found by** should say *torque* and **Repeat** should be a few counts.
   96 counts are 1 mm.
6. Press **All Cups**, then **Start Survey**.

| You see | Do this |
|---|---|
| *not found* | The tray is more than 5 mm below the pickup height. Increase **Search below pickup height**. |
| *stopped, no torque rise* | The tube stopped but the torque barely changed. Look at `lift_trace.csv` before trusting the height. |
| *The tube met something above the cup* | The survey stops there. Check the cup, then press **Raise Lift to Top**. |

**Stop After This Cup** ends with the lift up. **Stop Now** stops it where it is, so press
**Raise Lift to Top** next. The first cup is measured again at the end; a difference there is drift in
the lift's zero, not the tray. The calibration isn't changed.

Each survey saves its results in
`calibration/tray_survey/<YYYY-MM>/tray-survey-<YYYYMMDD-HHMMSS>/` under the data folder.
RAPID saves each cup as it goes, so a stopped survey keeps what it measured.

| File | Contents |
|---|---|
| `cups.csv` | One row per cup: planned and actual X and Y, floor height, how closely the touches agree, and the lift count back at the top switch |
| `touches.csv` | Every touch: time, height, torque at contact and torque while moving freely |
| `lift_trace.csv` | Every lift reading during each descent: time, position, target, position error, speed and torque |
| `survey.json` | Operator, settings and the summary |

RAPID sends the folder to the private `Institute-for-Rock-Magnetism/RAPID_data` repository on the
schedule in **File → Data Sync…**, once the survey has finished. Practice surveys in No-Comm mode go
in a `SIMULATED` folder that isn't sent.

`RapidPyMain.exe --open tray_survey` goes straight to this window after sign-in.

## Outputs, before the NRM run

1. **Diagnostics → USB-234 Output Test**: with the rod empty, switch the rod valve on and off
   and listen for it. Close the window.
2. **Diagnostics → Vacuum → Release / all vacuum outputs OFF**. It must report both outputs
   verified off. This is the first test of the USB-234's readback. If it fails, stop here: the
   queue would stop at the same point.

## The run

1. **Sample Queue → 1 File Registry**: choose the `.sam` file with **Browse…**. Keep **NRM**, untick **Down**,
   leave **Measurement blocks per cycle** at 1, then select **Add to registry**.
2. **2 Changer List**: for a single sample use **Pick from a file** and type its cup. For the
   whole file set **First sample in cup** and select **Add to changer list**. Put the samples in
   the cups the list shows, then select **Send list to command queue**.
3. **3 Command Queue**: check the order of Holder, Meas and Goto. Nothing has moved yet. Then select
   **4 Start changer** and answer the one question about the tray, the empty cup and the glass tube.
4. RAPID homes the lift, then X and Y, and measures the holder with its baselines.
5. It moves to the cup, picks up the sample, measures its height and moves it to the SQUID.
6. Afterwards it returns the sample to its cup and switches the vacuum off.

**Live Measure** opens when the changer starts. **This Run** shows the command that is running, the
next one, and a timed log. The log is also saved to one text file per day; **Open log folder** on the
Command Queue page shows it.

Watch for:

- **Lift speed.** The queue uses VB6's 25–35 million, about three times the 9.61 million set in XYZ Control.
- **A second, slower XY move.** RAPID repeats a move that lands more than 20 counts off, then
  accepts up to 101 counts (about 1.3 mm).
- **Grip.** There is no grip sensor. Watch the sample leave the cup.
- **"No specimen was found in cup N".** The lift reached the cup floor, so the valve stayed off.

## If something goes wrong

- **Halt** stops the run. Use the emergency stop for anything physical.
- **Pause** waits for the current stage to finish.
- After a failed stage the vacuum stays on so the sample can't drop. Secure the sample, then use
  **Diagnostics → Recover Interrupted Queue**, then **Shut Down Interrupted Queue**.
- To finish by hand, close RAPID Main and use XYZ Control, USB-234 Output Test and VRM Logger.
