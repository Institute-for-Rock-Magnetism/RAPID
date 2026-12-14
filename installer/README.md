# RapidPy Windows suite

Use Windows PowerShell 5.1 as the station user with a local NTFS install folder.
The pilot suite has 17 GUI launchers and `RapidPyMainConsole.exe`. They share
one `_internal` folder. Keep the full `dist\RapidPy` folder together when moving
a portable copy. No Python installation is needed to run a build. Hardware still
requires the appropriate vendor drivers, settings and station acceptance.

## Install or update

From the checkout, run the following command for an existing build.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\install_windows_apps.ps1
```

Open apps from **Start > RapidPy** or their desktop shortcuts. The installer
checks the SHA-256 inventory before and after copying to a new directory under
`%LOCALAPPDATA%\Programs\RapidPy\versions\<build-id>`. It switches the `current`
junction in one filesystem operation. Launchers use `current\<Exe>.exe` and
resolve their runtime to the physical version at startup. New launches use the
new build without unpacking a temporary copy. **Never stop an app to update it.**
Running apps keep their version. The installer records the active and previous
builds in `activation.json` and keeps both. It reports and preserves older
versions with open files or a manifest mismatch. Move any reported operator
files to station storage before retrying cleanup.

The installed System Shell starts panels in `%LOCALAPPDATA%\RAPID`. Settings
Editor looks for `VB6\Defaults.ini` under that directory. Set
`RAPID_STATION_DATA_DIR` to override the station folder. Existing INI files
in old builds stay in place. Use **Open INI** and **Save As** to copy them
to station storage.

[XYZ Control](../docs/xyz-control-user-manual.md) replaces Changer XY Control
and Up/Down Control in the suite. A normal update removes their Start menu links,
desktop links and App Paths entries for this installation. If Explorer cannot
remove a retired pin, the installer warns and continues. Unpin it manually.
The old batch wrappers now select XYZ Control. When selecting shortcuts directly,
use `-App xyz_control`. The installer rejects older bundles that still contain
the retired executables. Both Python packages remain available for development
and shared imports.

For active apps, existing Start menu links, desktop links and taskbar pins are retargeted in place.
Shortcut AppUserModelIDs come from [the app inventory](../tools/windows_apps.psd1).
The installer updates App Paths, replaces per-app registrations with one **RapidPy**
entry in Installed apps and removes idle legacy folders. It reports busy or
unrecognized folders. Rerun after normal shutdown to retry cleanup. Installed
apps runs the uninstaller from the installation's `installer` directory, so
the checkout can move. If Explorer cannot confirm removal of an active app’s taskbar pin,
uninstall stops with the target intact. Unpin the reported item and retry.

```powershell
# Preview the plan
.\tools\install_windows_apps.ps1 -WhatIf

# Install the whole suite and create only these new Start links
.\tools\install_windows_apps.ps1 -App af_tuner,gaussmeter_control -NoDesktop

# Supply a dist folder or the extracted suite itself
.\tools\install_windows_apps.ps1 -DistDir D:\Builds\RapidPy -InstallRoot D:\RapidPyApps

# Isolated filesystem installation without shortcuts, registry or taskbar changes
.\tools\install_windows_apps.ps1 -InstallRoot D:\Test\RapidPy -NoDesktop -FilesOnly

# Remove the suite and separate utility at the default root
.\tools\install_windows_apps.ps1 -Uninstall
```

`-App` accepts module names or executable stems. It limits new shortcuts.
`-NoDesktop` suppresses new desktop links. It leaves retired desktop links alone. Existing active links still migrate.
`-Uninstall -App rapid_main` removes the entire suite, as does selecting any
suite member for uninstall. Use `-App install_fwbell_drivers` for the separate
utility. Installing its shortcut does not install drivers. Running the utility
requires administrator approval. Busy files are left in place during uninstall.

## Build and verify

Use 64-bit Python 3.11 or newer with the declared build dependencies.

```powershell
python -m pip install 'setuptools>=69' wheel './RapidPy[build]'
.\tools\build_and_install_all.ps1
```

The script builds the suite once plus `dist\install_fwbell_drivers.exe`.
`-Skip` omits new shortcuts for named apps and can skip the separate driver
build. The per-app `build_windows.bat` wrappers build the same suite and select
one app for new links. Use `-Python` or `RAPIDPY_BUILD_PYTHON` to override
`.venv\Scripts\python.exe` and the fallback Python on PATH.

For artifacts only, set `RAPIDPY_SKIP_INSTALL=1` in the build shell. The
[build script](build_rapid_main.ps1) stages a fresh wheel and the launcher
inventory for [the suite spec](rapidpy_suite.spec). One analysis places Python
bytecode and native dependencies in `_internal`. The Inno Setup gaussmeter
recipe packages its launcher and that runtime. Only the driver uses a one-file spec.

```powershell
$env:RAPIDPY_SKIP_INSTALL = '1'
.\installer\build_rapid_main.ps1
```

Every suite build runs [check_suite.py](check_suite.py) before installation,
including artifact-only builds. A failed check stops the build. Each launcher
accepts `--self-check`. The check imports its entry point with
the hardware guard enabled and exits before creating any Qt application. The
script checks each imported function and exit status. For portable qualification
and release packaging see the [pilot guide](../docs/rapid-main-portable-release.md)
and [update guide](../docs/rapid-updates.md).

## Optional Windows 11 taskbar policy

Add `-PinTaskbar` to install using the Windows 11 Start Layout policy. The
installer writes an append-only `LayoutModification.xml` with the Start menu
links and sets `StartLayoutFile` and `LockedStartLayout` in
`HKCU\Software\Policies\Microsoft\Windows\Explorer`. Append preserves existing
personal and default pins. The installer saves the original values and types
before the first change. `-Uninstall -PinTaskbar` restores both values for the
user, including values that were originally absent. Domain or MDM policy may
override the local settings. [Microsoft policy mapping](https://learn.microsoft.com/en-us/windows/client-management/mdm/policy-csp-start#startlayout),
[Microsoft taskbar XML schema](https://learn.microsoft.com/en-us/windows/configuration/taskbar/xsd).

Microsoft documents that the taskbar-only Start Layout GPO locks the default
Start layout. Users can still rearrange, add, or remove taskbar pins unless
another policy restricts them. The GPO applies at the next sign-in and checks the
XML timestamp on each sign-in, applying a newer layout. A policy refresh can
restore removed policy pins. Windows 11 24H2 with KB5060829 and later supports
`PinGeneration` to honor user removals. This installer uses the default
repinning behavior. Newer Windows builds can also apply pins during policy
refresh without restarting Explorer. [Microsoft taskbar pin guidance](https://learn.microsoft.com/en-us/windows/configuration/taskbar/pinned-apps),
[Microsoft release preview notes](https://blogs.windows.com/windows-insider/2025/09/12/releasing-windows-11-builds-26100-6713-and-26200-6713-to-the-release-preview-channel/).
