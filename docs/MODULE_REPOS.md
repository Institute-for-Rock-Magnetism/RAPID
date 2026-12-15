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
| `RapidPy/rapidpy_common` | [rapidpy-common](https://github.com/Institute-for-Rock-Magnetism/rapidpy-common) | Shared backend: hardware transports, SilverMax/serial helpers, glass theme, updater |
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
2. Run the integration tests from RAPID: `tools/test_rapid_main.py`. The tests
   still live in `RapidPy/rapid_main/tests` and cover every module.
3. In RAPID, commit the new submodule pointer (`git add RapidPy/<module>`) and
   push. Build and install as before.

## Releases

- Each module has its own semantic version and tags `vX.Y.Z` in its own
  repository. An app with an update check reads its own version
  (`<package>.__version__`) and its own feed,
  `https://github.com/Institute-for-Rock-Magnetism/<repo>/releases/latest/download/latest.json`.
- RAPID's releases are suite releases: the integrated app plus the pinned
  module versions, listed in the release notes.
- Label every release by verified status: bench-verified, pilot, or released.
- Installs on the station stay check-only. Only `tools/install_windows_apps.ps1`
  switches the installed version.

## Still coupled (follow-up work)

Some modules import RAPID Main code, so they build and test only inside the
RAPID workspace for now:

- XYZ Control uses the twin model and cutaway, config and queue station code
  from `rapid_main`.
- DataViewer, Manual Measurement Harness and Sample Prep Queue Builder use
  RAPID Main data model, readers and the queue compiler. RAPID Main imports
  DataViewer back.

Moving that shared code (twin, config, data model, readers) into
`rapidpy-common`, and the per-module tests out of `rapid_main/tests` into each
module, makes those modules standalone.
