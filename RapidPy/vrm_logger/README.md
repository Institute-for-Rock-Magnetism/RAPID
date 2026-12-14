# RapidPy VRM Logger

Lightweight VRM decay logger and live viewer for 3-axis SQUID output, based on VB6 behavior from `frmSquid.frm` and `frmVRM.frm`.

## Features

- Cross-platform GUI (macOS and Windows) using `PySide6`
- Fast live plotting via `pyqtgraph`
- SQUID serial protocol at `1200,N,8,1`
- User-defined sampling interval in seconds
- `Linear` spacing (fixed interval) or `Log` spacing (multiplies wait each step)
- Display units as `Volts` or calibrated `Moment`
- CSV logging with time, raw volts, displayed values, and unit
- Lower-left console panel with timestamped runtime status messages
- Auto-scaling live graph on both axes during streaming
- Config persistence in `~/.rapidpy_vrm_config.json`
- Custom `VRM` icon for app window and compiled executables

## Connecting and choosing a CSV

In hardware mode, launch the logger with the SQUID attached over RS-232.
The background search tries the saved VRM port, then `squid.port` from
`RAPID_CONFIG` or `~/.rapid/config.json`, then the remaining serial ports.
It skips busy ports and ports assigned to other devices. Each port gets at
most one check within a roughly ten-second search. The console lists outcomes.
The [shared probe](../rapidpy_common/squid_probe.py) latches count and data
and requires numeric X-axis replies before connecting and saving the port.

If detection fails, use **Find SQUID** to retry, or **Refresh**, select the
known port and click **Connect**. Use **Disconnect** before searching again.
Take a baseline and start logging manually. The former `--autostart` option
no longer takes readings or starts a run.

The CSV field suggests `VRM_YYYY-MM-DD.csv` using the local date in the
previous output folder, initially the working directory. Existing names get
suffixes such as `_2` and `_3`. Type a path or use **Choose CSV** to keep a
custom name for this session. Only the folder carries over. After midnight,
**Start Logging** updates an untouched suggestion for the new day.

In **UMN Soft** (the default), **Sessions** toggles a resizable sidebar in **Live**. It remembers its width and visibility and lists the current recording above sessions grouped by day from the current CSV folder and up to 20 recent output folders. Filter by file name or date (YYYY-MM-DD), click **Refresh** to rescan, or right-click a row for **Open folder**. Select a row to inspect it in **History** without interrupting logging. Simulated runs appear only in practice mode.

## Practice from RAPID

With No-Communication enabled in the main app, open **Diagnostics → VRM Data
Collection**. The logger skips serial discovery and suggests the same dated
name in the output folder supplied by RAPID. Take a simulated baseline,
start logging, and stop to finalize the CSV and session manifest. Each session
has its own directory under `SIMULATED` next to the selected CSV path. The
manifest identifies the source as simulated.

## Visual Theme

Applied palette (UMN-inspired maroon and gold):

- `Maroon: #7A0219`
- `Gold: #FFCD34`

UI styling also prioritizes macOS-like typography and geometry:

- `SF Pro` family first, with graceful fallback to `Avenir Next`
- Rounded cards/controls and soft spacing for a native macOS feel
- Glass-like translucent cards, layered shadows, and glossy accents inspired by current Apple liquid-glass styling

## Serial Read Logic (matching VB6)

Per sample:

1. Latch all axes count: `ALC`
2. Latch all axes data: `ALD`
3. For each axis (`X`, `Y`, `Z`):
   - Read count: `<axis>SC`
   - Read data: `<axis>SD`
4. Compute axis value as `-(data + count)`

This mirrors `frmSQUID.getVal` with flux count mode active.

## Install

```bash
cd RapidPy/vrm_logger
python -m pip install -r requirements.txt
```

## Run

```bash
cd RapidPy/vrm_logger
python main.py
```

## Build Executables

### macOS

```bash
cd RapidPy/vrm_logger
chmod +x build_macos.sh
./build_macos.sh
```

The build script auto-generates icon assets and uses `assets/vrm_icon.icns` when available.

### Windows

```bat
cd RapidPy\vrm_logger
build_windows.bat
```

The build script auto-generates icon assets and packages with `assets/vrm_icon.ico`.

## Icon Assets

`assets/vrm_icon.svg` is the source of truth for the VRM Logger icon. Run the generator after editing it.

```bash
cd RapidPy/vrm_logger
python tools/generate_icon.py
```

The generator produces the following files.

- `assets/vrm_icon.png` (1024 × 1024)
- `assets/vrm_icon.ico` (16, 20, 24, 32, 40, 48, 64, 128, and 256 px)
- `assets/vrm_icon.icns` (on macOS when `sips` and `iconutil` are available)

If the SVG is missing, the generator uses `assets/vrm_icon_glyph.png`.

## Calibration Notes

Default factors come from VB6 defaults in `modConfig.bas`:

- `X = -3.410`
- `Y = -3.470`
- `Z = -2.516`

Set display units to `Moment` to apply these factors. Keep `Volts` for raw outputs.
