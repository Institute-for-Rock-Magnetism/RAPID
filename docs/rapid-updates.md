# RAPID and module update releases

Every installed app has a **Check for updates** button that shows the running
version beside two arrows, as in the U-Pb apps. It is at the bottom right of the
window. The USB-234 tester, the Susceptibility Meter and the COM Port Mapper's
tray window have it in the window itself.

- A click checks now and opens the result, with a link to the download page.
- Installed apps also check 8 seconds after opening and every 6 hours. A dot
  marks a new version. Source checkouts check only when you click.
- The check is one request for `latest.json` on GitHub.
- RAPID Main reads the releases of `Institute-for-Rock-Magnetism/RAPID`. Every
  other app reads the releases of its own repository.

Apps on the station only check. `tools/install_windows_apps.ps1` switches the
installed version. Until a signing key exists, the portable copy also only
checks. With one, only RAPID Main can install an update, and only to the
portable `RapidPyMain` folder.

## Adding the button to an app

Set `__version__` in the app's package and call the shared helper in `main()`
after `show()`:

```python
from rapidpy_common.updates import start_module_updates
from . import __version__

start_module_updates(window, "af_tuner", "RapidPy AF Tuner", __version__)
```

Pass `layout=` for a window without a status bar.
`RapidPy/rapid_main/tests/test_update_buttons.py` starts every app and fails if
its button is missing, hidden or reads the wrong feed.

## Module releases

1. Raise `__version__` in the module, push it, then build the suite in RAPID.
2. Write the feed. The URL is the suite download that contains the module.

   ```powershell
   python installer/write_check_feed.py --version 4.1.1 --notes-file notes.md --url https://github.com/Institute-for-Rock-Magnetism/RAPID/releases/download/v4.1.1/RapidPy-4.1.1-windows-x64.zip --out latest.json
   ```

3. Publish `v<version>` in the module's repository with `latest.json` attached.
   State the verified status in the title or notes. A pre-release is invisible to
   the button.

## Signing key

Generate the key once with the Tauri CLI.

```powershell
cargo tauri signer generate -w ~/.tauri/rapid-updater.key
```

Use an empty password with the current vendored release tool. Keep the private
key outside the repository. Paste the contents of `rapid-updater.key.pub` into
`PUBLIC_KEY` in `RapidPy/rapidpy_common/updates.py` before building the first
signed release. Builds with an empty key show that updates are unconfigured.

## Build and package

Set the same release version in `RapidPy/rapidpy_common/__init__.py` and
`RapidPy/pyproject.toml`. Use the Windows build environment and run the
portable build from the repository root. The bundle is written to
`dist/RapidPy`. See [the portable release guide](rapid-main-portable-release.md)
for build dependencies and verification.

```powershell
.\installer\build_rapid_main.ps1
python installer/package_release.py --sign-with "$HOME/.tauri/rapid-updater.key" --pubkey-file "$HOME/.tauri/rapid-updater.key.pub" --notes-file release-notes.md
```

Release notes must contain 1–600 characters of UTF-8 text. You can set
`RAPID_UPDATER_SIGNING_KEY` to the private-key path in place of `--sign-with`.
For an unsigned local zip and checksum, run `python installer/package_release.py`
with no signing arguments or key environment variable.

Packaging writes local assets under `dist/release/v<version>` by default.
Upload these four files to a GitHub release tagged `v<version>` and publish it
as the latest stable release.

- `RapidPy-<version>-windows-x64.zip`
- `RapidPy-<version>-windows-x64.zip.sig`
- `latest.json`
- `SHA256SUMS.txt`

The archive retains the portable updater layout. Keep the extracted folder named `RapidPyMain` and put it in a writable
location so RAPID can stage and apply signed updates.
