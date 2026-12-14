# RAPID Compiled Apps Manual Index

This index tracks the compiled RapidPy operator apps, the current manual source, and whether a dedicated VB6 transition sheet section exists in that manual yet.

## Current Compiled-App Manual Status

| App | Build output | Manual source | Website app page | VB6 transition sheet |
| --- | --- | --- | --- | --- |
| Gaussmeter Control | `dist/RapidPy/RapidPy_Gaussmeter.exe` | `docs/gaussmeter-user-manual.md` | `docs/site/apps/index.html#gaussmeter-control` | Yes |
| VRM Decay Logger | `dist/RapidPy/RapidPyVRM.exe` | `docs/vrm-logger-user-manual.md` | `docs/site/apps/index.html#vrm-decay-logger` | Not yet |
| ADwin Communications Tester | `dist/RapidPy/RapidPyADWin.exe` | `docs/adwin-comms-user-manual.md` | `docs/site/apps/index.html#adwin-comms` | Not yet |
| COM Port Mapper | `dist/RapidPy/RapidPyCOMMapper.exe` | README only | `docs/site/apps/index.html#com-port-mapper` | Not applicable yet |
| AF Tuner | `dist/RapidPy/RapidPyAFTuner.exe` | README today; long-form manual pending | `docs/site/apps/index.html#af-tuner` | Planned |
| XYZ Control (bench-untested) | `dist/RapidPy/RapidPyXYZ.exe` | [XYZ Control manual](xyz-control-user-manual.md) | `docs/site/apps/index.html#xyz-control` | Not yet |

XYZ Control replaces [Changer XY Control](changer-xy-control-user-manual.md) and [Up/Down Control](updown-control-user-manual.md) in the Windows suite. Their manuals and transition sheets describe the original source panels.

The [suite inventory](../tools/windows_apps.psd1) also covers bench and migration tools without dedicated manuals.

## Transition-Sheet Scope

A VB6 transition sheet should help an experienced operator answer three questions quickly:

1. Which VB6 form owned this workflow?
2. What is the Python app or panel name now?
3. Which actions, settings files, and safety assumptions changed in the migration?

The Up/Down manual is the current reference implementation for that format.

## Build Layout Reminder

The [Windows suite installer](../installer/README.md) keeps all app launchers
together with the shared runtime. Copy the whole `dist/RapidPy` folder for portable use.
