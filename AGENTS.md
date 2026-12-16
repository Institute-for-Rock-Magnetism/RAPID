# RAPID repository instructions

## Keep the public RAPID website current

- Update [the RAPID website](https://institute-for-rock-magnetism.github.io/RAPID/) when code reaches a public or operator-facing milestone. Examples include a new app or diagnostic, an important workflow change, newly supported hardware, a change in migration readiness, or a release that changes how users install or run RAPID.
- Edit the deployed source under `docs/site/` in the same change as the milestone. If the code is already merged, make a follow-up website commit. Update the affected app page in `docs/site/apps/index.html` and the homepage in `docs/site/index.html` when it introduces an app or changes a public project milestone.
- Describe what users can do, how to launch it, and any relevant hardware or installation requirements. Cite the source, documentation, or public release. Label bench, pilot, and released capabilities according to verified status. Use current screenshots only when they help explain the change.
- Check the affected page routes, links, and assets before pushing. The existing [Pages workflow](.github/workflows/pages.yml) deploys changes to `docs/site/` from `main`. After publication, verify the updated page at the public URL and record that URL in the milestone handoff.
- Keep routine refactors and internal-only fixes in the code history unless they change operator instructions or public status.

## Module repositories

- RAPID (this repository, `Institute-for-Rock-Magnetism/RAPID`) is the integrated app. Every other RapidPy module, including the shared backend `rapidpy_common`, is its own repository under `Institute-for-Rock-Magnetism`, pinned here as a git submodule at its old path `RapidPy/<module>`. The map, release rules and remaining coupling are in [docs/MODULE_REPOS.md](docs/MODULE_REPOS.md).
- Clone with `--recurse-submodules`; after a pull run `git submodule update --init --recursive`.
- Change a module inside `RapidPy/<module>`: commit and push there first, then commit the new pointer in RAPID and push. Never leave RAPID pointing at a module commit that is not on that module's `origin/main`.
- Each module keeps its own version (`<package>.__version__`) and tags `vX.Y.Z` in its own repository. RAPID releases are suite releases that list the pinned module versions. Label each release bench-verified, pilot or released by its verified status.
- Pushing a raised version to `main` publishes a release through GitHub Actions. Raise it only when a release is wanted, and add `## <version> · <verified status>` to that repository's `CHANGELOG.md` in the same push. Never publish releases by hand. See [docs/rapid-updates.md](docs/rapid-updates.md#releases).
- Modules never import `rapid_main`; shared code belongs in `rapidpy_common`. Each module's tests live in `RapidPy/<module>/tests`, integration tests in `RapidPy/rapid_main/tests`. Run all of them from RAPID with `tools/test_rapid_main.py`, or one module with `--suite <module>`.

## Install compiled apps on the station after every build

- Build the shared suite once with `tools/build_and_install_all.ps1` or any `RapidPy/*/build_windows.bat`. Run `tools/install_windows_apps.ps1` in the same session after compilation. The wrappers do this automatically unless the user requests an artifact-only build (`RAPIDPY_SKIP_INSTALL=1`). The separate FW Bell driver utility stays outside the suite.
- The installer verifies the entire `dist\RapidPy` bundle before switching the per-user `%LOCALAPPDATA%\Programs\RapidPy\current` junction to an immutable `versions\<build-id>`. Start menu shortcuts, desktop shortcuts, App Paths and taskbar pins use `current\<Exe>.exe`. Keep every shortcut's AppUserModelID from `tools/windows_apps.psd1`. Installed apps lists RapidPy once.
- Never stop a running RapidPy app. It may be driving hardware. The junction switches and running apps keep their version. Leave busy legacy folders and older versions intact and report them. A later installation retries cleanup.
- Agents running inside the Claude desktop app run the installer through the app's terminal (`run_in_terminal`), not the sandboxed shell, so the Start menu, desktop and `%LOCALAPPDATA%` changes are visible to Windows.
