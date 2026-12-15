# RAPID update releases

RAPID Main and RapidPy VRM Logger share the release feed for `Institute-for-Rock-Magnetism/RAPID`.
Station installs use the versioned Windows installer and only check for updates.
Only RAPID Main can install an update to the portable `RapidPyMain` folder.
Source checkouts check only when you click **Check now** and link to the GitHub
release page. The standalone VRM Logger and VRM inside the portable bundle
also offer manual checks and the release link.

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
