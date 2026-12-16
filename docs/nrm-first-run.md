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

## Outputs, before any motion

1. **Diagnostics → USB-234 Output Test**: with the rod empty, switch the rod valve on and off
   and listen for it. Close the window.
2. **Diagnostics → Vacuum → Release / all vacuum outputs OFF**. It must report both outputs
   verified off. This is the first test of the USB-234's readback. If it fails, stop here: the
   queue would stop at the same point.

## The run

1. **Sequence Builder**: NRM only.
2. **Sample Queue**: one sample, its cup number, Up only, AvgSteps 1.
3. **Run Queue**. Confirm the empty rod, then that the pulse IRM supply is off.
4. RAPID homes the lift, then X and Y, and measures the holder with its baselines.
5. It moves to the cup, picks up the sample, measures its height and moves it to the SQUID.
6. Afterwards it returns the sample to its cup and switches the vacuum off.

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
