# RapidPy ADwin Communication Tester User Manual

This manual describes the current RapidPy ADwin Communication Tester as shipped in the RAPID repository in May 2026. It covers installation prerequisites, Windows 11 ADwin setup, the current dense ADwin-side loopback path, the full user interface, result export, and troubleshooting.

The Windows 11 installation guidance in this manual is based on the lab upgrade document Directions Windows 11 Upgrade for RAPID.docx / Windows 11 Upgrade Recipe v1.1, especially the ADwin software and post-upgrade recovery sections.

---

## 1. Purpose

The ADwin Communication Tester is the low-risk bench-test utility for the RAPID ADwin subsystem. Use it to verify that:

- the ADwin Windows runtime is installed correctly,
- the board can be found and booted,
- the configured device number is correct,
- digital outputs drive the relay lines correctly,
- direct DAC and ADC channels are working,
- the legacy ADwin sine process can run on the board at a meaningful hardware-timed I/O rate,
- dense capture results can be saved as a plot image and as CSV data.

Use the jumpered loopback to verify communications before connecting the amplifier or AF coils. Section 9.4 covers a separate, bench-untested sine check with the station connected.

It is not the AF tuning UI, and it does not perform a full demagnetization run by itself.

---

## 2. Safety and Scope

Before using this tool:

- Use **Amplifier connected** whenever the amplifier or AF coils are connected. Unplug the station cable for DAC → ADC loopback tests.
- For direct DAC → ADC testing, use only the loopback jumpers in section 9.0.
- Treat the relay panel as a logic and wiring test, not as permission to energize the instrument rack.
- Return relay outputs to OFF when done.
- Return the DAC to 0 V when done with spot checks.

Recommended safe bench setup:

- ADwin powered on.
- USB or Ethernet connected.
- Relay box connected if digital-output verification is needed.
- A DAC1 → ADC01 loopback jumper plug on the ADwin's 37-pin D-sub (see section 9.0).
- No amplifier or coil chain connected during jumpered loopback work.

---

## 3. Required Hardware, Software, and Files

### 3.1 Hardware

| Item | Purpose |
|---|---|
| ADwin board compatible with the RAPID system | Real-time DAC, ADC, and digital I/O hardware |
| Windows 10 or Windows 11 PC | Hosts the ADwin runtime and RapidPy app |
| USB-B cable or configured Ethernet link | Connection to the ADwin board |
| Loopback jumper plug (male DB-37 breakout or wired plug) | Analog loopback testing (section 9.0) |
| Relay box connection | Optional relay verification |

### 3.2 Software

| Item | Purpose |
|---|---|
| ADwin Windows software package | Installs the ADwin DLLs, drivers, Adconfig, and boot files |
| RapidPy ADwin Communication Tester | Operator and diagnostic UI |
| Python / conda `paleomag` environment | Needed only for source-tree development runs |

### 3.3 Required runtime files

| File | Typical location | Why it matters |
|---|---|---|
| `adwin64.dll` | `C:\Windows\adwin64.dll` | Primary Windows DLL used by 64-bit RapidPy |
| `adwin32.dll` | Also installed by ADwin package | Used indirectly by some ADwin runtime layers and legacy tooling |
| `ADwin9.btl` | Usually `C:\ADwin\BTL\ADwin9.btl` or `C:\ADwin\ADwin9.btl` | Firmware / OS image booted onto the board |
| `sineout.T91` | `VB6/ADwin/sineout.T91` in the source tree | Compiled ADwin process used for dense board-timed sine capture |
| `~/.rapidpy_adwin_comms.json` | User home directory | Stores last-used ADwin tester settings |

Important details:

- ADwin does not appear as a COM port for this application. The app talks to the ADwin DLL stack directly.
- The dense loopback test uses the compiled ADwin process `sineout.T91`, not the `.abp` project file.
- In source-tree development runs, `sineout.T91` is expected in `VB6/ADwin/`.

---

## 4. Windows 11 Preparation and ADwin Installation

The RAPID Windows 11 upgrade recipe calls out a few operating-system settings that must be checked before older ADwin and VB6-era components are reinstalled.

### 4.1 Windows 11 settings to review before installing ADwin

Based on the upgrade recipe, review these Windows 11 features first:

- Core Isolation / Memory Integrity: disable it before installing or troubleshooting legacy ADwin components.
- Smart App Control: disable it if it blocks the ADwin installer or dependent legacy binaries.
- Controlled Folder Access: either disable it temporarily or add exceptions for RAPID and ADwin-related software, otherwise saving configuration files or exported test files can fail silently or produce access errors.

The upgrade document also recommends creating a Windows restore point before performing the ADwin reinstall on an upgraded system.

### 4.2 Install the ADwin package

1. Obtain the correct ADwin software package for the RAPID hardware.
2. Run the installer as Administrator.
3. Accept driver installation when Windows prompts.
4. Finish installation before connecting the RapidPy app.

What a successful install should leave behind:

- `adwin64.dll` available to Windows.
- ADwin boot files such as `ADwin9.btl` installed under the ADwin directory.
- Adconfig installed and usable.
- The ADwin board visible in Device Manager without a warning icon.

### 4.3 Verify the ADwin runtime files

PowerShell checks:

```powershell
Test-Path "C:\Windows\adwin64.dll"
Test-Path "C:\ADwin\BTL\ADwin9.btl"
Test-Path "C:\ADwin\ADwin9.btl"
```

DLL load sanity check from Python:

```powershell
conda activate paleomag
python -c "import ctypes; ctypes.WinDLL('C:/Windows/adwin64.dll'); print('ADwin DLL load OK')"
```

### 4.4 Use Adconfig to confirm the device number and boot ID

The upgrade recipe explicitly calls out Adconfig as the source of truth for device numbering and boot configuration after a Windows migration.

Use Adconfig to:

- confirm the ADwin hardware is visible,
- determine the current device number,
- determine the configured boot ID if the board configuration uses one,
- make sure the board numbering matches the RAPID expectation.

For the RAPID system, the expected device number is normally `1`.

If the Windows 11 upgrade changed the device number or caused the board to be rediscovered differently:

- correct it in Adconfig,
- document the final number,
- then use the Device # Diagnostics panel in the RapidPy app to confirm the DLL agrees with that number.

### 4.5 Post-upgrade recovery if the board is no longer recognized

The Windows 11 upgrade recipe also describes the failure mode where the ADwin-light-16 or related ADwin hardware is no longer recognized after the upgrade.

If that happens:

- inspect Device Manager first,
- repair or reinstall the ADwin driver package,
- reopen Adconfig and confirm the board appears there,
- verify the device number,
- only then return to RapidPy.

---

## 5. Launching the Application

### Built executable

```text
E:\Github\RAPID\dist\RapidPy\RapidPyADWin.exe
```

### Source-tree run

```powershell
conda activate paleomag
Set-Location E:\Github\RAPID\RapidPy\adwin_comms
python main.py
```

Open only one tester per station. A second launch reports that the tester is already open and exits. If another running app holds the outputs, the tester names the app and its PID and blocks board controls. Use that window to continue or close it, then select **Retry** in the tester. Closing the tester with a loopback coil held zeros both DACs and verifies the station's relay-off word before clearing the hold. If the owner has exited with an unfinished operation, the usual startup recovery checks apply.

On startup, wait for **Board ready · Outputs verified off**. The tester checks the configured board and recovers its outputs in the background.

Settings are persisted to:

```text
%USERPROFILE%\.rapidpy_adwin_comms.json
```

Saved settings include:

- board number,
- last BTL path,
- direct DAC and ADC channel choices,
- loopback DAC and ADC channel choices,
- frequency, amplitude, duration, and I/O rate,
- amplifier-connected drive cap (`amp_connected_max_v`),
- window geometry.

---

## 6. What the Software Does Internally

This section explains the current RapidPy behavior and how it differs from the older, host-polled loopback implementation.

### 6.1 DLL discovery and connection startup

At launch, the app:

- locates `adwin64.dll` automatically,
- searches for likely BTL file locations,
- checks the configured board and verifies its outputs in the background,
- updates the status label without freezing the UI.

The app does not rely only on raw return values from ADwin calls. It also checks the ADwin error channel so failures such as “device number is not known” are surfaced correctly.

### 6.2 Boot logic

At startup, the tester probes the configured device number before changing any outputs. A successful version check and valid relay readback identify a running board, including a version result of zero. If the version check reports ADwin error 2 or explicitly says the board is unbooted, the tester makes one boot attempt with the configured BTL, usually `C:\ADwin\ADwin9.btl` or the path found in the ADwin registry. Immediately after boot, the tester writes and verifies the station's relay-off word. Startup recovery stops running processes, zeros both DAC outputs, and checks the full off word again. A recovered tester operation is timestamped below **Connect / Boot** and in the log.

**Recover Outputs Off** runs the same checks and can boot an unbooted board to recover an interrupted tester operation. **Connect / Boot** normally probes the board. Select **Force reboot** to reload the configured BTL on demand.

On close, the tester stops active diagnostics and verifies outputs off even if no manual outputs are held. If verification fails or the check takes too long, the window stays open and offers **Retry** or **Close anyway (outputs NOT verified)**. **Close anyway** logs the warning and exits after a brief wait for any active board call. The next launch runs startup recovery.

### 6.3 Device-number diagnostics

The Device # Diagnostics panel scans candidate device numbers through the ADwin DLL and reports whether each candidate looks real.

This is specifically useful after:

- a Windows reinstall,
- a Windows 11 upgrade,
- ADwin driver repairs,
- any change where the board appears but the expected device number no longer works.

### 6.4 Dense ADwin-side loopback capture

The sine loopback test is no longer PC-timed sample-by-sample I/O.

The current app uses the same strategy the legacy VB6 RAPID code used for high-rate AF tuning and clipping work:

1. It loads the compiled ADwin program `sineout.T91` onto the board.
2. It writes PAR and FPAR values to configure frequency, amplitude, channel assignment, and process timing.
3. It converts the requested I/O rate into ADwin `processdelay` using:

```text
processdelay = int(1_000_000 / io_rate_hz * 40)
```

4. The board generates and acquires the waveform at board timing.
5. The ADwin process stores raw dense samples into `DATA_31` and `DATA_32`.
6. RapidPy bulk-reads those arrays after the process completes.
7. The app plots the returned DAC and ADC traces and allows export to PNG and CSV.

Why this matters:

- requesting `5000 Hz` now means a board-timed acquisition request,
- the plot reflects dense data captured by the ADwin process,
- the PC is no longer the sample clock for this test.

### 6.5 Result export

The plot panel now supports:

- Save Plot: writes the current plot image,
- Save CSV: writes the captured time, DAC, and ADC arrays.

This is intended to make each loopback run documentable and repeatable.

---

## 7. User Interface Overview

By default, **Controls** sits above **Console & Self-Test** on the left. **Loopback Signal Plot** fills the right column. Each column holds one or two cards.

![Default ADwin tester workspace with the safety strip above the cards](site/images/adwin-comms-workspace.png)

- Drag a card by its header or six-dot grip. The maroon targets show where it can go. To put the console under the waveform, drag its header to **Below Loopback Signal Plot**. Drop on **Swap with** to exchange two cards. Press **Esc** to cancel.
- Drag a thin divider to resize the cards. You can also press **Tab** to focus a divider, then use the arrow keys to move it 16 pixels at a time. **Home** resets just that divider.
- Use **⌃** to fold a card to its header and **⌄** to expand it. On the plot, these buttons hide or show only the capture overview. Use **‹** on the top left card to fold the whole left column and **›** on the narrow strip to bring it back.

The header, readouts, **Drive Limit**, **Stop Capture**, and **Recover Outputs Off** stay above the cards. When relay wiring needs confirmation, the amber warning and **Relay Wiring Setup** button stay there too.

On exit, the tester saves the window size and position, card positions, divider settings, folded cards and column, and the selected control and console tabs. Older dock layouts and unreadable settings open with the defaults. Choose **View → Reset Layout** or press **Ctrl+Shift+R** to restore the default arrangement and tabs and clear the saved layout.

---

## 8. Detailed UI Description

## 8.1 Board Configuration

Controls on this card:

- Board #: ADwin device number. Usually `1`.
- BTL file: full path to the firmware boot file.
- Browse: choose the BTL file manually.
- Connect / Boot checks whether the configured board responds.
- Force reboot: force a reflash even if the board already appears live.
- Run Self-Test: start the automated hardware checks.

Status label meanings:

- **Board ready** means the board is responding.
- **Outputs verified off** means the tester completed its output checks.
- **Recovered unfinished operation at HH:MM** records when the tester cleared its saved operation.
- **Action needed** gives the next step when the board or outputs could not be verified.

Recommended normal workflow:

1. Leave Board # at `1` unless diagnostics prove otherwise.
2. Leave the BTL file on the known ADwin path unless the installation is non-standard.
3. Wait for **Board ready · Outputs verified off**.
4. Use **Force reboot** when you need to reload firmware on a responding board.

## 8.2 Relay Test (Digital Outputs)

The six buttons show the logical relay state (**Engaged** or **Released**) and the physical level (**HIGH** or **LOW**). **Read State** decodes the full board readback using the station wiring. **Digout** shows the physical output word. Switching **AF common** either on or off disconnects both coil selections in that same word. After switching common on, select the coil you want. A coil preset selects common and one coil together after a verified off interval.

For example, the proposed bench wiring assigns bit 0 to active-high AF common, bit 1 to active-low transverse and bit 2 to active-low axial. Bits 3 through 5 are unused. These example words apply only to that wiring. The source change is bench-untested.

| Selection | Logical bits engaged | Physical Digout |
|---|---|---|
| **All Relays Off** | None | 0x06 |
| **AF common** alone | 0 | 0x07 |
| **Select Axial AF** | 0 and 2 | 0x03 |
| **Select Transverse AF** | 0 and 1 | 0x05 |

**Power loss or an unbooted board drives the outputs to zero. This connects active-low relays.** Software cannot prevent that interval. Keep amplifier drive disabled during setup and verify the relay box before use. When shutting the station down, switch the AF amplifier off before the ADwin, because its outputs drop to zero when it loses power. After each boot or process load, the tester writes and checks the station's off word before proceeding. A board indication cannot prove contact position.

Before engaging a relay, the tester requires both DACs acknowledged at 0 V and all ten process slots stopped or empty. **Recover Outputs Off** stops processes, zeros both DACs and verifies the full off word. With unconfirmed wiring, only off and single logical bits are available outside setup. Direct DAC tests and Sine Loopback can run with relays verified off. Coil firing requires confirmed wiring.

### Relay wiring setup

**Bench-untested.** Use the Windows station with the ADwin-light-16 and its driver installed. Keep amplifier drive disabled and the pulse/IRM supply off or disconnected throughout setup. The tester cannot measure capacitor voltage or relay contact position.

1. Stop sine capture, set both DACs to 0 V and use limited drive mode. Wait for **Board ready**. In **Relays → Relay Wiring Setup...**, confirm the amplifier and pulse supply are off. The normal Relays tab uses the saved logical roles. The setup table lets you command physical levels directly.
2. Turn on **Raw relay test**. It starts disarmed. The tester takes the hardware lease, checks for pending work, verifies the saved off word, checks all ten process slots and requires acknowledgments for both DAC zeros. Resolve any refusal before testing.
3. For each bit from 0 to 5, press **LOW** and **HIGH** separately. Watch and listen at the relay box. Compare **Commanded** and **Read back** for the entire six-bit word. A mismatch stops testing. Switching bits first releases the previous output and checks the off word. Unchecked lines retain their saved off level while you identify them.
4. In **Observed relay**, choose **Engaged (up/connected) when HIGH** or **Engaged when LOW**. Assign **AF common**, **Axial AF**, **Transverse AF**, **IRM relay** or **Unused**. Only unused lines may remain **Not checked**. The logical state uses the last readback and your current choice. The safe-off column shows the level each bit needs for release. Press **All released** to apply and verify those levels. Check the box physically.
5. Choose **Save**, review the safe-off, axial, transverse and IRM words, then enter your name. Confirm axial alone and transverse alone. Then confirm that every coil is disconnected with all relays off. If something stays connected, answer **No**. Nothing is saved, and the relays that stayed connected need **Engaged when LOW**. For each IRM bit, confirm only its IRM relay switches. For each unused bit, confirm no coil relay or LED changes. After the last check the tester verifies the new off word and saves the roles, polarity, operator and UTC time. **Verify all relays are released at the hardware before enabling drive.**

**Identify each output** and **Confirm current wiring** retain the guided checks. Review the proposed engagement levels before starting either path. Check the prefilled operator name before confirming.

**Cancel**, **Esc** and window close discard edits and verify the saved off word. A failed check offers **Retry** or **Close anyway (outputs NOT verified)**. Closing anyway is logged and leaves the tester in recovery. Keep drive disabled until the board and relay box are verified.

The tester, AF Tuner, AF Clip Test and RAPID main share `%LOCALAPPDATA%/RAPID/station/relay_wiring.json`. Version 2 stores low-engaging bits in `active_low`. Version 1 remains all active-high until saved. Legacy masks are unconfirmed proposals. Offline edits require live reconfirmation. Idle operations reload confirmed changes. If a connection reports changed wiring, reconnect before using field outputs. For an unfinished operation, recover the original station binding before continuing.

## 8.3 Device # Diagnostics

This card is for recovery and configuration confirmation.

Controls:

- Scan 1–10: test candidate device numbers via the DLL,
- Use Selected #: apply the selected detected device number.

Use this after:

- ADwin reinstall,
- Windows 11 migration,
- hardware changes,
- any situation where device `1` no longer responds as expected.

## 8.4 Direct DAC / ADC

This card performs immediate analog spot checks without using the dense loopback process.

DAC controls:

- DAC channel selector,
- output voltage field,
- Write DAC button.

ADC controls:

- ADC channel selector,
- Read button,
- readback label.

Use this card for simple channel sanity checks such as:

- write `+1.000 V`,
- read the matching ADC channel,
- confirm the measurement is close.

## 8.5 Loopback Test

**Test** chooses what the board plays:

- **AF ramp, calibrated (peak field)**: VB6's Calibrated Ramp. Enter the peak field in mT. The coil's calibration table in RAPID main turns it into the ADC voltage to reach.
- **AF ramp, uncalibrated (peak ADC voltage)**: VB6's Uncalibrated Ramp. Enter the ADC voltage to reach.
- **Constant sine**: a fixed amplitude for a set time, for jumpered loopback and wiring checks.

### AF ramps (pilot)

Ramps ran on the instrument on 22 and 23 December 2026. Some, on both coils, showed sudden jumps in the ADC curve. The cause is not confirmed. After every ramp, check that both sides of the ADC curve are smooth. Don't treat samples with AF until repeated ramps are clean.

A ramp needs **Axial AF** or **Transverse AF**. It rises until the ADC reaches its target, holds briefly and falls to zero. Frequency, ramp speeds, hold time and calibration come from RAPID main's **Settings → AF Demag**, and the ramp is planned by the same code as an AF step in RAPID main.

As in VB6, the drive is not fixed. The board starts from a calculated drive and raises it until the ADC reaches the target. If the monitor signal fails, that search could otherwise run up to the coil's full voltage. So each ramp has its own cap: 50% over the drive it should need, never above the coil's ramp limit or the **Amplifier cap**. RAPID main uses the same cap, with the coil's ramp limit as its maximum.

The drive it should need comes from the ADC/drive ratio of the coil's recent good runs in the AF history. With no good run saved, the cap is 50% over VB6's starting drive, which is usually too low to reach the target. Run **Constant sine** on that coil once to measure it, and again after changing the amplifier gain. The line above **Run AF Ramp** shows the target, the expected drive, the cap and the approximate time.

After the ramp the status line gives the ADC peak, the field it stands for, and the drive it took:

- **Reached the target**: the monitor got there.
- **Stopped short at this run's drive cap**: the monitor read less than expected. Check its signal and the amplifier.
- **Ended below the target before the drive cap**: check the monitor signal and its cable.

The field is calculated from the ADC voltage and the saved table. Only a gaussmeter measures the real field. Start with a low peak such as 5 mT. The whole ramp appears on the signal plot and in **Run History**. In RAPID main, an AF step that stops short is reported as failed, because the sample did not get the full field. **Stop Capture** ends a ramp at once with both DACs at 0 V.

### Constant sine

Parameters:

- Frequency. Selecting a coil sets and locks it to that coil's frequency from RAPID main's **Settings → AF Demag**. A run at any other frequency is refused. With **None**, the frequency is free.
- Amplitude
- Duration
- IO Rate. Selecting a coil raises it when it is too slow for the coil's frequency.
- DAC channel
- ADC channel
- **Coil** — **None (relays released)**, **Axial AF** or **Transverse AF**. The adjacent hex word shows the expected physical output, including active-low bits. The last relay readback selects a coil only if it matches the complete saved pattern for that coil. Otherwise the choice defaults to **None**. Changing the choice prepares the next run. It does not switch the relays immediately.

The sampling hint displays the effective samples per cycle:

```text
samples_per_cycle = io_rate / frequency
```

Practical guidance:

- below 20 samples per cycle: the plot will look sparse or jagged,
- 20 to 40: usable,
- 40 or more: visually smooth.

Buttons:

- Run Sine Loopback: launches the dense board-timed capture,
- Stop: requests an early stop.

Status line examples:

- `Idle`
- `Running on ADwin… 55.0 Hz, 0.500 V, 0.2 s, 90.9 samples/cycle`
- `Done.`
- `Stopped.`
- `Error.`

### Drive limit

The tester starts in **Amplifier connected** mode on every launch. In **Direct DAC / ADC**, set **Amplifier cap** from 0.05 to 9.999 V. The default is 1.0 V, which is also used if the saved setting is missing or invalid. The cap applies to the sine peak amplitude and to both polarities of either direct DAC channel. Self-Test scales its ±5 V checks to the cap and marks the scaled points in the results.

**Write DAC** and the Self-Test DAC loopback steps can drive within the selected limit before relay wiring is confirmed when the board reads back all relays off. Zero both DACs before switching relays on.

For a jumpered bench test with the station cable unplugged and the amplifier disconnected or switched off, select **Loopback only - full range (amplifier unplugged)** and confirm **Use full range**. The tester releases any held coil and verifies outputs off before unlocking full range. This mode locks **Coil** to **None** and allows up to 9.999 V of sine amplitude and ±10 V on a direct DAC write. The mode stays visible above the controls. If a held DAC output exceeds a newly selected cap, the tester verifies the outputs off before applying the change.

### Run history

Every loopback run is saved with its full DAC and ADC waveforms. Open **Run History** beside the console log to list past runs with their time, test, coil, frequency, drive, ADC level and ratio. Select a run to show it on the signal plot, where the same zoom, curve switches, **Save Plot** and **Save CSV** apply. Looking at old runs never changes the board outputs. A new run replaces the saved one on the plot. **AF Tuner → History** compares runs from all RAPID apps.

## 8.6 Loopback Signal Plot

![Dense loopback waveform example](images/adwin-comms-plot-waveform.png)

Maroon shows the DAC drive and teal shows the ADC monitor. Tick or untick **DAC out** and **ADC in** above the plot to show either curve alone where they overlap. The voltage range then fits the curve that is shown. The voltage range follows the samples visible on the time axis. At wide zoom, the plot preserves the minimum and maximum of each displayed sample block.

- Scroll over the plot or time axis to zoom in time around the cursor. Hold **Ctrl** while scrolling over the plot, or scroll over the voltage axis, to zoom in voltage.
- Left- or middle-drag to pan. Drag an axis to pan only that axis. Right-drag or **Shift**+left-drag to box-zoom both axes. Voltage zoom, voltage pan, and box zoom hold the voltage range until you reset.
- With the plot focused, use **+**/**−** to zoom time, the left/right arrows to pan time, the up/down arrows to pan voltage, and **Esc** to cancel a box.
- Drag the highlighted overview region or its handles to change the time span. Click the overview to center the current span.
- Hover over the main waveform to read the nearest sample's time in milliseconds and both voltages.
- Click **Fit**, double-click the main plot, or press **Home** or **F** to show the full capture and restore automatic voltage scaling. Click **5 Periods** to zoom around the last hovered sample or the drive peak.
- Click **Clear Plot** to clear the capture and reset the axes.
- Click **Save Plot** for an image of the current view or **Save CSV** for all captured `time_s`, `dac_v`, and `adc_v` samples.

The plot export is intended for documenting a completed test run. If no capture is loaded, the app warns instead of writing an empty result file.

## 8.7 Hardware Self-Test Results

This panel shows a per-step pass/fail list and a summary line.

It is intended to answer one question quickly: is the board and its basic I/O path healthy enough to move on to the next stage?

## 8.8 Console

The console records timestamped actions and errors.

Typical messages include:

- connection attempts,
- boot success or failure,
- ADC and DAC spot checks,
- dense capture summary,
- saved file paths,
- self-test completion summary.

Use Clear Console only to reduce clutter; it does not reset hardware state.

---

## 9. Standard Operating Procedure

## 9.0 DAC → ADC loopback wiring (ADwin-light-16)

The station ADwin is an ADwin-light-16 with its analog inputs and outputs on one 37-pin D-sub, so the loopback is made with two jumpers in a plug on that socket rather than a BNC cable. Hover **Run Self-Test**, **Run Sine Loopback** or the warning in the Sine Loopback card to see the same diagram in the app.

![ADwin-light-16 DAC1 to ADC01 loopback wiring](site/images/adwin-light16-loopback-wiring.png)

| Jumper | From | To |
|---|---|---|
| A | pin 1, DAC1 | pin 5, ADC01 (+) |
| B | pin 20, AGND DAC | pin 23, ADC01 (−) |

1. Click **Recover Outputs Off**. Leave the amplifier off.
2. Unplug the station cable (amplifier drive and current monitor) from the ADwin's 37-pin socket.
3. Fit both jumpers, preferably in a male DB-37 breakout or solder-cup plug; bare wires pushed into the female socket can spread its contacts. The ADC inputs are differential and need a ground reference, so jumper A alone gives a floating, meaningless reading.
4. Never connect pins 18, 19 or 36: they are the +12 V, +5 V and −12 V supply outputs.
5. Keep **DAC 1** and **ADC 1** selected. ADC channel 1 is ADC01, the AF monitor input VB6 used.
6. To test beyond the amplifier cap, select **Loopback only - full range (amplifier unplugged)** and confirm **Use full range** after checking the cable and jumpers.
7. Click **Run Self-Test**. Expect the positive, negative, and 0 V steps to pass. The nonzero steps use ±5 V or the configured cap if lower in **Amplifier connected** mode. For a full-range sine check, run at 877 Hz, 50000 Hz IO rate, and 2 s at 1, 3, 6, and 9 V. The ADC should follow the drive with a gain close to 1.
8. Click **Recover Outputs Off**, return to **Amplifier connected**, and remove the jumper plug before refitting the station cable for AF work.

The pin numbers are from ADwin's Pin Assignments document, pages 3–4, and the manual's calibration test connector; both are archived in [docs/vendor/adwin](vendor/adwin/README.md). The diagram is generated by `RapidPy/adwin_comms/tools/generate_loopback_diagram.py`.

## 9.1 Initial bring-up on a freshly configured machine

1. Verify the ADwin software package is installed.
2. Verify `adwin64.dll` exists.
3. Verify `ADwin9.btl` exists.
4. Confirm the device number in Adconfig.
5. Start the ADwin Communication Tester.
6. Confirm the status reaches **Board ready · Outputs verified off**.
7. Follow the **Action needed** message if the check fails.

## 9.2 Relay verification

1. Connect / Boot the board.
2. Select the axial preset, then the transverse preset.
3. Watch the relay box LEDs.
4. Use **Read State** to verify each selection against the saved wiring. The example in section 8.2 uses words 3 and 5 respectively.
5. End with **Recover Outputs Off**.

## 9.3 Direct analog loopback spot check

1. Fit the loopback jumpers (section 9.0).
2. Set DAC to `+1.000 V` and write it.
3. Read the ADC channel.
4. Repeat at `0.000 V` and `-1.000 V` if the cap allows it. For larger values such as `+5 V` and `-5 V` above the cap, follow the full-range procedure in section 9.0.
5. Return DAC to `0.000 V`.

## 9.4 Dense sine loopback test

### Jumpered DAC → ADC check

Suggested first test:

- Frequency: `55 Hz`
- Amplitude: `0.500 V`
- Duration: `0.2 s` to `1.0 s`
- IO Rate: `5000 Hz`
- DAC Ch: `1`
- ADC Ch: `1`

Procedure:

1. Fit the loopback jumpers (section 9.0).
2. Set **Test** to **Constant sine**, select **None (relays released)** and enter the loopback parameters.
3. Click Run Sine Loopback.
4. Wait for completion.
5. Inspect the returned waveform shape.
6. Click Save Plot and Save CSV if the result is worth keeping.

Expected outcomes:

- the DAC trace should show the commanded waveform,
- the ADC trace should track it if the cable and channel selection are correct,
- if the ADC trace stays near 0 V, the most likely problem is missing loopback jumpers or wrong ADC channel.

### Station coil check (bench-untested)

1. Use the station connection with **no loopback jumpers**. Keep the amplifier off and select **Amplifier connected**. Coil selection requires confirmed relay wiring.
2. In **Loopback**, set **Test** to **Constant sine**. Check **Coil** and the expected word against **Relays → Read State**, or choose **Axial AF** or **Transverse AF**. Use a peak amplitude within the lowest of 0.8 V, the configured amplifier cap and the selected coil’s ramp limit.
3. Click **Run Sine Loopback** with the amplifier off. Expect a DAC sine trace and an ADC trace near zero. Each run releases held outputs during initialization, then selects and verifies the requested coil with both DACs at zero.
4. After **Done**, check that the tester reports both DACs at 0 V and the intended coil held. Verify the relay box before enabling the amplifier. Repeat the run with the amplifier on to see the monitor signal on the ADC trace.
5. A completed run or clean **Stop Capture** leaves the verified coil engaged. Use **Recover Outputs Off** when finished. Closing the tester also releases the relays. On error the tester attempts full release. If verification fails, keep drive disabled and recover the outputs before continuing.

## 9.5 Save the test results

After a capture completes:

1. Click Save Plot to save a visual record of the waveform.
2. Click Save CSV to save the numerical data.
3. Record the device number, BTL file, DAC channel, ADC channel, frequency, amplitude, duration, and I/O rate in your lab notes.

---

## 10. Saved Results

### 10.1 Plot image

Save Plot writes the current plot widget to an image file.

Typical use:

- bench-test documentation,
- comparing two loopback runs,
- attaching proof of a passing test to lab notes or issue reports.

### 10.2 CSV export

Save CSV writes a three-column table:

| Column | Meaning |
|---|---|
| `time_s` | sample time in seconds |
| `dac_v` | reconstructed DAC waveform in volts |
| `adc_v` | measured ADC waveform in volts |

This CSV is the correct artifact to analyze the loopback numerically in Python, Excel, MATLAB, or Origin.

---

## 11. Technical Reference

### 11.1 Key software paths

| Item | Path |
|---|---|
| App entry point | `RapidPy/adwin_comms/main.py` |
| Main UI | `RapidPy/adwin_comms/adwin_comms/app.py` |
| Shared ADwin wrapper | `RapidPy/rapidpy_common/adwin_af.py` |
| Dense capture process | `VB6/ADwin/sineout.T91` |
| Manual source | `docs/adwin-comms-user-manual.md` |

### 11.2 Important behavior of the dense capture path

- The loopback waveform is produced by the ADwin process on the board.
- Dense samples are stored into `DATA_31` and `DATA_32`.
- RapidPy bulk-reads those arrays after the process reaches its done state.
- This is why a `5000 Hz` request can produce a meaningful dense waveform even though host-polled Python I/O could not sustain that rate.

### 11.3 Device readiness versus version reporting

On this RAPID system, it is possible for:

- `ADboot()` to succeed,
- digital I/O to work,
- and `Test_Version()` still to report `0`.

A zero version can still accompany **Board ready · Outputs verified off** after a successful boot and output check.

---

## 12. Troubleshooting

## 12.1 The app says the ADwin DLL is missing

Symptoms:

- connect never succeeds,
- the app reports DLL not found,
- hardware actions remain unavailable.

Fix:

- reinstall the ADwin software package,
- verify `C:\Windows\adwin64.dll` exists,
- click **Retry**.

## 12.2 The board is present in hardware but the app cannot find it

Check, in order:

- Adconfig sees the board,
- Device Manager shows the board without a warning icon,
- the configured device number is correct,
- the Device # Diagnostics panel identifies the same device number.

If Windows 11 changed the device number during upgrade or reinstall, correct it in Adconfig and test again.

For error **11** or **3000**, check USB cable and power, confirm **Board #** matches ADconfig, then click **Retry**.

## 12.3 ADwin error 2 during the version check

After a power cycle, the version check can time out until firmware is loaded. The tester tries the configured BTL once at startup and verifies outputs afterward. If it still shows **Action needed**, check USB cable, power, and the BTL path, then click **Recover now**.

## 12.4 Dense capture says Process file missing

The dense loopback path requires `sineout.T91`.

For a source-tree run, confirm this file exists:

```text
E:\Github\RAPID\VB6\ADwin\sineout.T91
```

If you are running a packaged build, ensure the same compiled ADwin process is bundled or distributed with the app in the expected location.

## 12.5 ADC trace is flat near zero

Most common causes:

- no loopback jumpers, or only jumper A fitted (the ADC inputs are differential and need jumper B too),
- wrong ADC channel,
- wrong DAC channel,
- cable connected to the wrong panel connector.

Start with direct DAC and ADC spot checks before blaming the dense capture path.

## 12.6 Export fails when saving plot or CSV

Common causes:

- Controlled Folder Access is blocking the write,
- the destination folder is read-only,
- the file is open in another program.

If Windows 11 security features are managed tightly on the lab machine, add an exception for the app or save to a location known to be writable.

## 12.7 The board stopped being recognized after a Windows 11 upgrade

Use the upgrade recipe guidance:

- check Device Manager,
- reinstall the ADwin driver package,
- re-open Adconfig,
- verify the device number and boot configuration,
- retry from the RapidPy app only after the board is visible again in the ADwin tools.

## 12.8 An unfinished hardware treatment requires verified recovery

Use **Recover Outputs Off** with the original board number and BTL for an unfinished tester operation. The tester clears the operation only after verifying outputs off. If the banner directs you to RAPID main, recover the operation there before retrying in the tester.

---

## 13. Build and Deployment Notes

For source builds of the Windows executable:

```powershell
Set-Location "E:\Github\RAPID\RapidPy\adwin_comms"
conda run -n paleomag cmd /c build_windows.bat
```

The repository GitHub Pages workflow deploys only the checked-in `docs/site` directory. If documentation screenshots or homepage card text are changed, the corresponding files under `docs/site` must also be updated so the published site matches the source docs.

---

Document updated May 2026.
