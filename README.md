<p><img src="RapidPy/rapid_main/assets/rapid_main_icon.png" alt="RapidPy automated sample-handling system" width="128"></p>

# RAPID — RapidPy Paleomagnetic System

> **VB6 → Python 64-bit modernisation** of the UC Berkeley RAPID paleomagnetic magnetometer controller.

The original VB6 source is archived at [sourceforge.net/projects/paleomag](https://sourceforge.net/projects/paleomag/) (GPLv3). The `VB6/` folder in this repo contains the Berkeley-specific variant operated on the Hargraves magnetometer, upgraded 2024-2025 and deployed at the Institute for Rock Magnetism (University of Minnesota, 2025).

Modern replacements live under `RapidPy/` — self-contained Python apps with a shared hardware abstraction layer and a unified UMN maroon-and-gold UI style.

---

## Current Progress

The integrated main app now has a portable Windows pilot build with six bundled
helper tools. Launch `dist/RapidPy/RapidPyMain.exe`; copy the entire directory
to move it to another computer. See the [portable release and operator
guide](docs/rapid-main-portable-release.md) for verification, rebuilding,
operator workflow, and the remaining VB6 replacement gates.

RapidPy is now beyond the initial three-app milestone. The repository currently contains seven released modules, additional in-progress migration panels, and bench or support utilities, with public app pages under the GitHub Pages site and a shared Windows pilot suite under `dist/RapidPy/`.

- **Website overview:** https://institute-for-rock-magnetism.github.io/RAPID/
- **Interactive system map:** https://institute-for-rock-magnetism.github.io/RAPID/architecture.html
- **App pages:** https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html
- **Manual index:** [docs/compiled-apps-manual-index.md](docs/compiled-apps-manual-index.md)

### Module repositories

RAPID is the integrated app. Each module under `RapidPy/` is its own repository
under [Institute-for-Rock-Magnetism](https://github.com/Institute-for-Rock-Magnetism)
with its own releases, pinned here as a git submodule. Clone with
`git clone --recurse-submodules https://github.com/Institute-for-Rock-Magnetism/RAPID.git`.
See [docs/MODULE_REPOS.md](docs/MODULE_REPOS.md).

Every installed app shows its version beside two arrows. Click it to check that
module's releases. See [docs/rapid-updates.md](docs/rapid-updates.md).

### Module Snapshot

| App | Status | Module | Current packaging | Documentation |
|---|---|---|---|---|
| Gaussmeter Control | Released | `RapidPy/gaussmeter_control` | `dist/RapidPy_Gaussmeter.exe` | [Manual](docs/gaussmeter-user-manual.md) · [App page](https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html#gaussmeter-control) |
| VRM Decay Logger | Released | `RapidPy/vrm_logger` | `dist/RapidPyVRM.exe` | [Manual](docs/vrm-logger-user-manual.md) · [App page](https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html#vrm-decay-logger) |
| ADwin Communications Tester | Pilot (v4.1.3) | `RapidPy/adwin_comms` | `dist/RapidPyADWin.exe` | [Manual](docs/adwin-comms-user-manual.md) · [App page](https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html#adwin-comms) |
| COM Port Mapper | Released | `RapidPy/com_port_mapper` | `dist/RapidPyCOMMapper.exe` | [README](RapidPy/com_port_mapper/README.md) · [App page](https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html#com-port-mapper) |
| XYZ Control | Bench pilot · XY verified (v4.1.3) | `RapidPy/xyz_control` | `dist/RapidPy/RapidPyXYZ.exe` | [Manual](docs/xyz-control-user-manual.md) · [App page](https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html#xyz-control) |
| RapidPy DataViewer | Released utility | `RapidPy/data_viewer` | Source launcher today | [App page](https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html#data-viewer) |
| AF Tuner | In progress | `RapidPy/af_tuner` | `dist/RapidPyAFTuner.exe` | [README](RapidPy/af_tuner/README.md) · [App page](https://institute-for-rock-magnetism.github.io/RAPID/apps/index.html#af-tuner) |
| RAPID v4 System Shell | In progress | `RapidPy/system_shell` | `dist/RapidPySystemShell.exe` | [README](RapidPy/system_shell/README.md) |
| DC Motor Control | Migration / bench | `RapidPy/dc_motor_control` | `dist/RapidPyDCMotors.exe` | [README](RapidPy/dc_motor_control/README.md) |
| AF Clip Test | Bench utility | `RapidPy/af_clip_test` | `dist/RapidPyAFClipTest.exe` | [README](RapidPy/af_clip_test/README.md) |

### Recent Highlights

- **Tiling, macOS-glass main app:** `rapid_main` panels and tool windows now tile like Omarchy/Hyprland. You get workspaces 1–5, drag-to-dock, monocle, Ctrl+Alt key bindings, a launcher, and a classic single-page mode. The window has a macOS-style glass look with traffic-light tiles. See the [tiling canvas guide](docs/tiling-canvas.md).
- **Windows fit the screen:** standalone apps open at their requested size up to 94% of the screen, never clip their content, and can be maximised. The old shared guard capped them at 35% of the screen width.
- **SQUID settings follow VB6:** 1200,N,8,1, a 1 s read delay and one block per position. Import `Paleomag_v3.INI` on the lab PC before hardware runs.
- **SQUID read rate, live stream and motion capture:** the operator sets the SQUID sample rate. A live stream window shows the filtered signal and its spectrum. Opt-in continuous capture records the SQUID while the specimen descends the borehole and turns 90°, then fits the coil-pass and rotation models. The capture is auxiliary and is never used for published results. See the [guide and bench validation plan](docs/squid-stream-and-motion-capture.md).
- **Glassmorphism instrument panels:** Gaussmeter, Changer XY and ADwin share a new frosted-glass theme (`rapidpy_common/glass.py`) with status-chip headers. They also fit the 1280×720 minimum workspace instead of opening clipped.
- **COM Port Mapper:** released Windows utility for serial-role discovery and saved machine-local COM assignments before launching hardware apps.
- **XYZ Control** replaces the separate Changer XY Control and Up/Down Control launchers in the Windows suite. Both original panels remain available from source for development.
- **RapidPy DataViewer:** released lightweight palaeomagnetic viewer for CIT `.sam`, MagIC `measurements.txt`, and legacy CSV data, with 2D/3D directional views, stereonet, intensity and paleointensity quicklooks, rule-based next-step hints, automatic file watching, and a generated app icon.
- **Docs and site:** GitHub Pages homepage, hash-routed app pages, refreshed screenshots, module icons, and a compiled-app manual index now track the public migration surface.

---

## Architecture

[![RapidPy architecture: operator shell and panels feed a queue compiler and measurement worker; a bracketed acquisition, flux-count guard, and holder correction sit inside the P0 integrity gates and publish through a bundle transaction; fail-closed hardware contracts reach the SQUID, sample changer, AF demagnetiser, and vacuum system.](docs/site/images/rapidpy-architecture.png)](https://institute-for-rock-magnetism.github.io/RAPID/architecture.html)

**[Open the interactive system map ↗](https://institute-for-rock-magnetism.github.io/RAPID/architecture.html)** — pan, zoom, hover any box for its source files, or step through four guided views:

| View | What it shows |
|---|---|
| [01 · Measurement block path](https://institute-for-rock-magnetism.github.io/RAPID/architecture.html#view=measurement-path) | One specimen from the sequence panel to a published, provenance-stamped output bundle |
| [02 · Flux-count rejection](https://institute-for-rock-magnetism.github.io/RAPID/architecture.html#view=flux-rejection) | A one-count step between the bracketing zeros is rejected; the holder correction never moves |
| [03 · Fail-closed hardware mode](https://institute-for-rock-magnetism.github.io/RAPID/architecture.html#view=fail-closed) | A missing driver, port, adapter, or calibration blocks preflight instead of becoming a simulator |
| [04 · Evidence and replay](https://institute-for-rock-magnetism.github.io/RAPID/architecture.html#view=evidence) | Recorded blocks replay through the same guard, and only a complete run is ever published |

Reading it left to right: the **operator shell** drives a **workflow engine**, which runs the
**measurement core** — a bracketed acquisition (zero, four orientations, zero), a flux-count
guard that validates before it reduces, and a measured holder correction. Only an accepted
block reaches the transactional bundle writer. The **hardware abstraction** composes that core
and fails closed, so every instrument is reached through exactly one serial adapter.

The diagram is generated with [archify](https://github.com/tt-a1i/archify) from a typed JSON
source of truth — see [docs/architecture/](docs/architecture/) to regenerate it.

### Repository layout

```
RapidPy/
├── rapidpy_common/          # Shared hardware layer
│   ├── ui.py                # UMN maroon/gold liquid-glass style sheet
│   ├── hardware.py          # Quicksilver motor protocol + motion helpers
│   ├── adwin_af.py          # ADwin AF ramp backend
│   └── gaussmeter.py        # gm0.dll / FW Bell wrapper + reading helpers
├── gaussmeter_control/      # Released FW Bell 908A operator panel
├── vrm_logger/              # Released three-axis SQUID VRM decay logger
├── adwin_comms/             # Released ADwin I/O diagnostic tester
├── com_port_mapper/         # Released serial-role discovery utility
├── af_tuner/                # In-progress AF coil tuning panel
├── af_clip_test/            # Bench utility for AF clipping workflows
├── changer_xy_control/      # Released stage-centric XY changer panel
├── updown_control/          # Released Z-axis / vacuum / MeasPos panel
├── dc_motor_control/        # Broader motor migration surface
├── system_shell/            # In-progress subsystem launcher
└── data_viewer/             # Standalone demagnetisation data viewer
```

---

## Build & Distribution

Build and install the Windows pilot suite with `tools\build_and_install_all.ps1`.
The 17 GUI launchers and Main Console share one `dist\RapidPy\_internal` runtime.
Open them from Start under RapidPy. The FW Bell driver utility is separate.
See the [installation guide](installer/README.md) and [executable inventory](tools/windows_apps.psd1).

---

## Additional Documentation

| Document | Description |
|---|---|
| [compiled-apps-manual-index.md](docs/compiled-apps-manual-index.md) | Current compiled-app status, manual coverage, and VB6 transition-sheet tracking |
| [docs/architecture/](docs/architecture/) | Typed JSON source and regeneration steps for the interactive system map |
| [docs/site/architecture.html](docs/site/architecture.html) | Generated interactive system map published on GitHub Pages |
| [docs/site/index.html](docs/site/index.html) | Static source for the GitHub Pages homepage |
| [docs/site/apps/index.html](docs/site/apps/index.html) | Static source for the GitHub Pages app-detail pages |
| [fw-bell-gaussmeter-user-guide.md](docs/fw-bell-gaussmeter-user-guide.md) | Operator setup, driver installation, DLL placement, and GUI usage |
| [fw-bell-gaussmeter-developer-guide.md](docs/fw-bell-gaussmeter-developer-guide.md) | Direct driver work, helper usage, SCPI communication |
| [gaussmeter-user-manual.md](docs/gaussmeter-user-manual.md) | Full Gaussmeter Control app manual |
| [vrm-logger-user-manual.md](docs/vrm-logger-user-manual.md) | VRM Decay Logger full manual |
| [adwin-comms-user-manual.md](docs/adwin-comms-user-manual.md) | ADwin Communications Tester manual |
| [xyz-control-user-manual.md](docs/xyz-control-user-manual.md) | XYZ Control manual (bench-untested) |
| [changer-xy-control-user-manual.md](docs/changer-xy-control-user-manual.md) | Legacy XY Sample Changer manual |
| [updown-control-user-manual.md](docs/updown-control-user-manual.md) | Legacy Up/Down Control manual |

---

## Licence

GPLv3 — see [LICENSE](LICENSE).

