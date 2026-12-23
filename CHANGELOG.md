# Changelog

Raising `__version__` with a matching entry here publishes a release when it reaches `main`.
Each heading is `## <version> · <verified status>`.

## 4.1.4 · pilot

Used on the instrument:

- **SQUID Height Survey** scans a thin chip or a short core through the measurement zone, fits the best height and can save it as MeasPos after you confirm. Run with a chip and a 1-inch core on 22 December 2026.
- **ADwin tester** runs VB6-style AF ramps, with the frequency locked to the coil and the drive capped. Some ramps, on both coils, showed sudden jumps in the monitor signal, and the cause is not confirmed. **Don't treat samples with AF until your own ramps are clean.**
- **COM Port Mapper** has movable panels and a USB-234 panel.
- **Tray Survey** keeps a history and can set the tray bottom.
- **Error badge** explains a problem and offers the fix. Every sign-in on the instrument asks to home, with a live 3D view.

Tested in simulation, not yet through a complete run on the instrument:

- **Sample Queue follows VB6's steps**: File Registry, Changer List, Command Queue, Start changer. The changer list has VB6's cup menu, multi-selection, Undo and the XY stage beside it. VB6's faults when adding and deleting samples are fixed.
- **Live Measure** shows each reading as it arrives, with equal-area, Zijderveld and moment plots, every earlier step, and a run log.
- **Start changer** asks one question, then homes, centers and measures, as VB6 does.
- **Shutdown checklist** when RAPID quits, or was force-quit, during a run.
- **AF drive cap** in RAPID main: 50% over what the ramp should need, never above the coil's limit.
- **XY Tray Alignment**, **DC Motors by name**, and **Help search** (F1 or Ctrl+K).
- Data Viewer has movable panels and saves figures as SVG, PDF or 600 dpi PNG.

The first NRM run on the instrument homed, centered and measured the holder. It was stopped because the samples were too tall. No sample run has been completed yet.

## 4.1.3 · pilot

- **Tray Survey works on the instrument.** On 18 December 2026 it surveyed all 99 cups of the station's tray. Every touch stopped on the lift's torque, and the cup floors agreed to 0.05 mm. Its results are kept in the data folder.
- **Startup in VB6's order**: after sign-in RAPID asks whether to home the motors. The operator has homed with it on the instrument several times.
- **Data Sync** (File → Data Sync…) commits the data folder, pulls and pushes to GitHub at the interval you choose, and waits while the instrument is busy. It works only with a data folder chosen in Settings.
- **Sample Queue** loads samples in VB6's order and writes every run to the sample's own VB6 files.
- **Data Viewer** draws a 3D Zijderveld diagram.
- **Windows open with the title bar on the screen** in every app.
- **VRM Logger** no longer crashes when the live plot is resized.
- Not yet verified on the instrument: the first NRM run from Sample Queue.

## 4.1.2 · pilot

- **New icons** for RAPID Main and all 16 module apps, in the programs, windows, taskbar and app headers.
- Nothing else in the apps changed since 4.1.1, or 4.1.2 for USB-234 Output Test and XYZ Control.
- Changer XY and Up/Down Control are retired apps kept as libraries. They stay at 4.1.1.
