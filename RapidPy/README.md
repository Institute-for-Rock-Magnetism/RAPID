# RapidPy Subsystem Apps

RapidPy now contains multiple subsystem control apps to support a staged VB6 -> Python transition.

## Apps

- `com_port_mapper`: COM sweep and RAPID device identification helper for Windows serial adapters
- `gaussmeter_control`: 908A gaussmeter operator panel backed by the legacy `gm0.dll` driver
- `vrm_logger`: VRM logging and SQUID live plotting
- `af_tuner`: AF coil tuning panel based on `frmAFTuner`
- `af_clip_test`: AF clipping-test panel based on the clipping workflow inside `frmAFTuner`
- `changer_xy_control`: hole/sample list and queue prep based on `frmChanger`
- `updown_control`: vertical axis controls based on `frmDCMotors` up/down panel sections
- `dc_motor_control`: general motor panel based on `frmDCMotors`
- `system_shell`: operator launcher for all converted subsystem panels

## Shared Layer

- `rapidpy_common/ui.py`: shared UMN maroon/gold liquid-glass style
- `rapidpy_common/hardware.py`: VB6-aligned Quicksilver motor protocol, movement, and conversion utilities
- `rapidpy_common/adwin_af.py`: ADWIN AF ramp backend (`boot/load/set params/start/readback`)
- `rapidpy_common/gaussmeter.py`: shared `gm0.dll` wrapper, reading conversion helpers, and gaussmeter probe entry points

Implemented parity highlights:

- Up/down `HomeToTop` switch-stop behavior and sample pickup/dropoff torque choreography
- XY table `HomeToCenter` and `MoveToCorner` limit-switch guided routines
- AF relay selection through ADWIN digital output bit setting before AF ramps

## Transition Plan

1. Keep each subsystem app familiar and standalone for operators.
2. Validate protocol-accurate hardware behavior on Windows against machine limits and safety interlocks.
3. Merge app backends into a single orchestrated control app once workflows are validated.

## Install and verify the integrated application

Python 3.11 or newer is required. From the `RapidPy` directory, install the
distribution and its declared runtime dependencies:

```powershell
python -m pip install .
python -m rapid_main --check-startup
rapid-main
```

`--check-startup` is read-only and does not open the UI or connect to hardware.
It reports required and optional modules, the packaged icon path, and the exact
configuration file selected by `RAPID_CONFIG` (or
`%USERPROFILE%\.rapid\config.json`). A malformed existing configuration is a
startup blocker instead of being silently treated as defaults.

The wheel also installs console entry points for AF Tuner, Data Viewer,
Gaussmeter Control, XYZ Control, VRM Logger, and Webcam Viewer. The main app
prefers checkout scripts during development and automatically uses these
installed modules in a packaged environment.

To build and inspect the same wheel used by clean-environment verification:

```powershell
python -m pip wheel --no-deps --no-build-isolation --wheel-dir dist .
python -m pip install --no-deps --target clean-install dist\berkeley_rapidpy-*.whl
```

Install normally (without `--no-deps`) for an operator machine. The
`--no-deps` form is intended only for verification in an environment where the
declared dependencies are already present.

## USB-234 output bench test

On Windows with MCC Universal Library installed, use **Diagnostics → USB-234
Output Test** in RapidPy Hardware mode with the station idle. To run the same
test independently, launch `rapid-usb234-test` after installing RapidPy, run
`python RapidPy/usb234_output_test/main.py` from the repository root, or open
`RapidPyUSB234Test.exe` in the portable bundle.

The tester selects the connected USB-234 or prompts for a serial number when
several are connected. Disconnect the IRM and ARM lines and confirm the setup
to initialize all outputs. DIO0–DIO7 and AOUT0–AOUT1 have dedicated controls and
**Off** buttons. AOUT0 accepts 0.000–1.000 V. The active output stays set until
you switch it off, reset all outputs, or close the test. As in VB6, changing a
level writes only that line, and **Off** drives the line to its VB6 off level and
holds it: High for DIO0 (ARM relay) and DIO1 (IRM fire), Low for DIO2, DIO3, DIO5
and DIO6. The tester connects to the board once and stays connected until you
close it, because reconnecting between commands can pulse the lines. VB6 never drives DIO4 or DIO7, so Off returns those to input mode. Keep
DIO0 and DIO1 disconnected from the IRM/ARM box: the board powers up with every
line weakly pulled low, and low fires the IRM. Open **Test Guide** for meter
setup, pin numbers, and expected readings.

Cooling air (DIO2) and the rod vacuum valve (DIO6) can stay on and switch while
XYZ Control connects, homes or moves. Turning the rod vacuum off during a move
can drop a sample, and the tester shows a reminder while XYZ is moving. The other
outputs wait until XYZ stops. One output is active at a time, so turning the
cooling air on turns the rod vacuum off.

## iPhone and iPad companion

Open **File → Mobile Companion → Start sharing / Pair device** to share the
current workflow, sample, step, elapsed time, and instrument status. Sharing
starts read-only. **Allow remote workflow control** lets paired devices request
pause, resume, or halt through the same workflow handlers as the desktop.

The desktop bridge listens on `127.0.0.1:8765`. Forward `/rapid/v1` through
the station's private WebSocket-capable TLS proxy. Enter the address phones use
to reach that proxy (for example `station.example.org`) once in the pairing
window; RAPID remembers it in `companion.json` beside its settings and shows a
QR code. Scan it with the device camera or **Scan Pairing Code** in the app,
then confirm **Connect** on the device. The key can still be typed by hand.

The pairing window can stay open during a run without blocking remote
commands. **Stop sharing** revokes all connections and retires the key.
Restarting sharing creates a fresh key and QR code.
See the [RAPID Mobile setup guide](https://duserzym.github.io/rapidmobile/guide/).
