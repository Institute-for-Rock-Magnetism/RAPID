# Changelog

Raising `__version__` with a matching entry here publishes a release when it reaches `main`.
Each heading is `## <version> · <verified status>`.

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
