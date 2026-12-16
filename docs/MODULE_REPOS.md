# RAPID module repositories

Status: adopted 2026-12-15. RAPID is the integrated application. Each RapidPy
module is its own repository under the
[Institute for Rock Magnetism](https://github.com/Institute-for-Rock-Magnetism)
organization, with its own history, version and releases. This is the layout of
the U-Pb lab suite (`upblab` pins its modules; RAPID pins its modules too).

## Repositories

| Path in RAPID | Repository | Role |
| --- | --- | --- |
| (this repository) | [RAPID](https://github.com/Institute-for-Rock-Magnetism/RAPID) | Integrated app: RAPID Main (`RapidPy/rapid_main`), the suite build and station installer, integration tests, VB6 reference, website |
| `RapidPy/rapidpy_common` | [rapidpy-common](https://github.com/Institute-for-Rock-Magnetism/rapidpy-common) | Shared backend: hardware transports, SilverMax/serial helpers, station config, data model, file readers and writers, instrument twin, glass theme, updater |
| `RapidPy/xyz_control` | [rapidpy-xyz-control](https://github.com/Institute-for-Rock-Magnetism/rapidpy-xyz-control) | XYZ Control |
| `RapidPy/adwin_comms` | [rapidpy-adwin-comms](https://github.com/Institute-for-Rock-Magnetism/rapidpy-adwin-comms) | ADwin Communications Tester |
| `RapidPy/af_clip_test` | [rapidpy-af-clip-test](https://github.com/Institute-for-Rock-Magnetism/rapidpy-af-clip-test) | AF Clip Test |
| `RapidPy/af_tuner` | [rapidpy-af-tuner](https://github.com/Institute-for-Rock-Magnetism/rapidpy-af-tuner) | AF Tuner |
| `RapidPy/changer_xy_control` | [rapidpy-changer-xy-control](https://github.com/Institute-for-Rock-Magnetism/rapidpy-changer-xy-control) | Changer XY (retired app, library for XYZ) |
| `RapidPy/com_port_mapper` | [rapidpy-com-port-mapper](https://github.com/Institute-for-Rock-Magnetism/rapidpy-com-port-mapper) | COM Port Mapper |
| `RapidPy/data_viewer` | [rapidpy-data-viewer](https://github.com/Institute-for-Rock-Magnetism/rapidpy-data-viewer) | DataViewer |
| `RapidPy/dc_motor_control` | [rapidpy-dc-motor-control](https://github.com/Institute-for-Rock-Magnetism/rapidpy-dc-motor-control) | DC Motor Control |
| `RapidPy/gaussmeter_control` | [rapidpy-gaussmeter-control](https://github.com/Institute-for-Rock-Magnetism/rapidpy-gaussmeter-control) | Gaussmeter Control |
| `RapidPy/manual_measurement_harness` | [rapidpy-manual-measurement-harness](https://github.com/Institute-for-Rock-Magnetism/rapidpy-manual-measurement-harness) | Manual Measurement Harness |
| `RapidPy/sample_prep_queue_builder` | [rapidpy-sample-prep-queue-builder](https://github.com/Institute-for-Rock-Magnetism/rapidpy-sample-prep-queue-builder) | Sample Prep Queue Builder |
| `RapidPy/settings_editor` | [rapidpy-settings-editor](https://github.com/Institute-for-Rock-Magnetism/rapidpy-settings-editor) | Settings Editor |
| `RapidPy/susceptibility_meter` | [rapidpy-susceptibility-meter](https://github.com/Institute-for-Rock-Magnetism/rapidpy-susceptibility-meter) | Susceptibility Meter |
| `RapidPy/system_shell` | [rapidpy-system-shell](https://github.com/Institute-for-Rock-Magnetism/rapidpy-system-shell) | System Shell |
| `RapidPy/updown_control` | [rapidpy-updown-control](https://github.com/Institute-for-Rock-Magnetism/rapidpy-updown-control) | Up/Down (retired app, library for RAPID Main) |
| `RapidPy/usb234_output_test` | [rapidpy-usb234-output-test](https://github.com/Institute-for-Rock-Magnetism/rapidpy-usb234-output-test) | USB-234 Output Test |
| `RapidPy/vrm_logger` | [rapidpy-vrm-logger](https://github.com/Institute-for-Rock-Magnetism/rapidpy-vrm-logger) | VRM Decay Logger |
| `RapidPy/webcam_viewer` | [rapidpy-webcam-viewer](https://github.com/Institute-for-Rock-Magnetism/rapidpy-webcam-viewer) | Webcam Viewer |

Each module repository was split from RAPID with `git subtree split`, so its
commits keep their original authors, dates and messages.

## How RAPID pins modules

Every module is a git submodule at its old path, so `RapidPy/pyproject.toml`,
`installer/build_rapid_main.ps1`, `tools/build_and_install_all.ps1` and
`tools/test_rapid_main.py` work unchanged. The submodule commit recorded in
RAPID is the pin: a RAPID release names exactly which module commits it ships.

Clone with modules:

```powershell
git clone --recurse-submodules https://github.com/Institute-for-Rock-Magnetism/RAPID.git
```

Update an existing checkout after a pull:

```powershell
git submodule update --init --recursive
```

## Working on a module

1. Change the code inside `RapidPy/<module>` (that folder is the module's own
   repository), commit there and push to the module's `main`.
2. Run that module's tests, then everything, from RAPID (see [Tests](#tests)).
3. In RAPID, commit the new submodule pointer (`git add RapidPy/<module>`) and
   push. Build and install as before.

## Releases

- Each module has its own semantic version and tags `vX.Y.Z` in its own
  repository. Every installed app has a Check for updates button that reads its
  own version (`<package>.__version__`) and its own feed,
  `https://github.com/Institute-for-Rock-Magnetism/<repo>/releases/latest/download/latest.json`.
- **GitHub publishes releases.** Pushing a raised `__version__` with a matching
  `CHANGELOG.md` entry to `main` tests, builds and publishes that repository.
  Each module's `.github/workflows/release.yml` calls RAPID's
  `module-release.yml`; the suite uses RAPID's `release.yml`. See
  [rapid-updates.md](rapid-updates.md#releases).
- RAPID's releases are suite releases: the integrated app plus the pinned
  module versions, listed in the release notes.
- Label every release by verified status in its changelog heading: bench-verified,
  pilot, or released.
- Installs on the station stay check-only. Only `tools/install_windows_apps.ps1`
  switches the installed version.

## Dependencies between modules

Dependencies point one way: RAPID Main uses the modules, and every module uses
`rapidpy_common`. No module imports RAPID Main when it loads.
`RapidPy/rapid_main/tests/test_module_independence.py` imports every file of
every module with `rapid_main` blocked and fails if that changes.

Some modules also use a sibling module. Clone it next to them:

| Module | Also needs |
| --- | --- |
| XYZ Control | Changer XY, DC Motor Control |
| Changer XY | DC Motor Control |
| COM Port Mapper | Susceptibility Meter |
| Manual Measurement Harness | RAPID Main, only to start a run |

The Manual Measurement Harness exists to exercise RAPID Main's measurement
worker. It opens without RAPID Main and shows a message if a run is started
without it.

### Shared code that moved out of RAPID Main

This code moved to `rapidpy_common` on 2026-12-15. Change it there:

| Old name | New name |
| --- | --- |
| `rapid_main.twin` | `rapidpy_common.twin` |
| `rapid_main.panels.twin_cutaway`, `rapid_main.panels.twin_presenter` | `rapidpy_common.twin_cutaway`, `rapidpy_common.twin_presenter` |
| `rapid_main.config`, `holder_model`, `magnetometer` | `rapidpy_common.config`, `holder_model`, `magnetometer` |
| `rapid_main.data_model`, `geometry`, `analysis`, `specimen_paths`, `thermal`, `treatment_labels` | the same names in `rapidpy_common` |
| `rapid_main.io` readers, writers and bundles: `bundle_history`, `bundle_publication`, `cit_sam`, `magic_method_codes`, `magic_specimen_writer`, `magic_writer`, `measurement_bundle`, `rmg_reader`, `rmg_writer`, `sam_reader`, `specimen_reader`, `specimen_writer` | the same names in `rapidpy_common.io` |
| `rapid_main.queue_compiler`, `queue_station`, `glass_theme`, `communication_log`, `dac`, `susceptibility_transport` | the same names in `rapidpy_common` |
| `rapid_main.hardware_contracts._build_motor_controller_config` | `rapidpy_common.motor_config.build_motor_controller_config` |

The old names still work. Each is an alias of the same module object, so classes
are identical under both names. New code should use the new names.

## Tests

Each module keeps its own tests in `RapidPy/<module>/tests`. Tests that cover
RAPID Main, or several modules together, stay in `RapidPy/rapid_main/tests`.
Fakes shared by several modules are in `rapidpy_common/tests`.

```powershell
.\.venv\Scripts\python.exe tools\test_rapid_main.py
```

```powershell
.\.venv\Scripts\python.exe tools\test_rapid_main.py --suite xyz_control
```

The first command runs every suite, each in its own process. Module suites run
without RAPID Main on the path. `--pattern test_x.py` finds a file in any suite.

Use this runner on the station PC. It blocks hardware access and redirects the
settings, and a plain `python -m unittest` does neither. Some older VRM Logger
tests are written for pytest; the runner lists them as not run.

Modules have no build files of their own. The suite, the installed apps and each
module's release are built with RAPID's files.
